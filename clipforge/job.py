"""Módulo de orquestração de jobs de ingestão e transcrição do ClipForge.

Gerencia o ciclo de vida e a persistência dos artefatos (source.json, transcript.json,
transcript.md, execution.json) sem sobrescrever jobs anteriores sem autorização explícita.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from .jobpaths import work
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

from clipforge.audio import AudioExtractor, AudioTimelineMapping
from clipforge.inspector import MediaInspection, MediaInspector
from clipforge.transcriber import (
    ParakeetTranscriber,
    TranscriptionResult,
    WhisperConfig,
    WhisperTranscriber,
    build_hierarchical_overview,
    create_transcriber,
    get_runtime_tool_versions,
)
from clipforge.runtime import digest, file_identity, operation_lock, read_json, write_json


class JobError(Exception):
    """Exceção base para erros relacionados a jobs de processamento."""


class JobExistsError(JobError):
    """Exceção levantada quando um job já existe e overwrite=False."""


def sanitize_job_name(name: str) -> str:
    """Sanitiza o nome base para uso seguro em nomes de diretório multiplataforma."""
    clean = re.sub(r"[^\w\-_.]", "_", name)
    return re.sub(r"_+", "_", clean).strip("_")


def generate_job_id(source_path: Path | str) -> str:
    """Gera um identificador de job estável e descritivo baseado no nome da mídia e timestamp/hash."""
    path = Path(source_path)
    stem = sanitize_job_name(path.stem)[:30]
    short_hash = hashlib.sha256(path.as_posix().encode("utf-8")).hexdigest()[:6]
    date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"job-{date_str}-{stem}-{short_hash}"


@dataclass
class JobArtifacts:
    """Coleção de referências para os artefatos persistidos de um job."""

    job_id: str
    job_dir: Path
    source_json_path: Path
    audio_path: Path
    transcript_json_path: Path
    transcript_md_path: Path
    execution_json_path: Path
    hierarchical_overview_path: Path

    def to_dict(self) -> dict[str, str]:
        return {
            "job_id": self.job_id,
            "job_dir": self.job_dir.as_posix(),
            "source_json": self.source_json_path.as_posix(),
            "audio": self.audio_path.as_posix(),
            "transcript_json": self.transcript_json_path.as_posix(),
            "transcript_md": self.transcript_md_path.as_posix(),
            "execution_json": self.execution_json_path.as_posix(),
            "hierarchical_overview": self.hierarchical_overview_path.as_posix(),
        }


class IngestionJobRunner:
    """Orquestrador da fatia de ingestão e transcrição do ClipForge."""

    def __init__(
        self,
        jobs_root_dir: Path | str = "jobs",
        inspector: MediaInspector | None = None,
        audio_extractor: AudioExtractor | None = None,
        transcriber: WhisperTranscriber | ParakeetTranscriber | None = None,
    ):
        self.jobs_root_dir = Path(jobs_root_dir).resolve()
        self.inspector = inspector or MediaInspector()
        self.audio_extractor = audio_extractor or AudioExtractor()
        self.transcriber = transcriber or create_transcriber("auto")

    def run(
        self, source_path: Path | str, job_id: str | None = None,
        overwrite: bool = False, compute_source_hash: bool = True, resume: bool = False,
    ) -> JobArtifacts:
        src = Path(source_path).resolve()
        actual_id = job_id or generate_job_id(src)
        directory = (self.jobs_root_dir / actual_id).resolve()
        if directory.parent != self.jobs_root_dir:
            raise JobError("job_id deve identificar uma pasta direta de jobs.")
        # Keep the lock outside the job to preserve the existing nonempty-job check.
        with operation_lock(self.jobs_root_dir / ".locks" / f"{actual_id}.lock"):
            try:
                return self._run(src, actual_id, overwrite, compute_source_hash, resume)
            except Exception as error:
                checkpoint_path = directory / "ingestion-checkpoint.json"
                if checkpoint_path.exists():
                    checkpoint = read_json(checkpoint_path)
                    if checkpoint.get("status") == "running":
                        checkpoint.update(status="failed", error=str(error)[:1200])
                        write_json(checkpoint_path, checkpoint)
                raise

    def _run(
        self,
        source_path: Path | str,
        job_id: str | None = None,
        overwrite: bool = False,
        compute_source_hash: bool = True,
        resume: bool = False,
    ) -> JobArtifacts:
        """Executa a inspeção, extração de áudio, transcrição e gravação dos artefatos.

        Aplica proteção estrita contra sobrescrita não autorizada de jobs pré-existentes.
        """
        src = Path(source_path).resolve()
        if not src.is_file():
            raise JobError(f"Arquivo de origem de mídia não encontrado: {src}")

        actual_job_id = job_id or generate_job_id(src)
        job_dir = (self.jobs_root_dir / actual_job_id).resolve()

        checkpoint_path = job_dir / "ingestion-checkpoint.json"
        identity = {"source": file_identity(src), "config": self.transcriber.config.to_dict(),
                    "hash_requested": compute_source_hash, "versions": get_runtime_tool_versions(),
                    "engine": digest([Path(__file__).read_text(encoding="utf-8"),
                                      Path(__file__).with_name("transcriber.py").read_text(encoding="utf-8"),
                                      Path(__file__).with_name("audio.py").read_text(encoding="utf-8")])}
        checkpoint = read_json(checkpoint_path) if resume and checkpoint_path.exists() else {}
        if resume and checkpoint.get("identity") != identity:
            raise JobError("Retomada sem checkpoint compatível. Use outro job ou reprocessamento explícito.")
        if resume and checkpoint.get("status") == "completed":
            artifacts = checkpoint.get("artifacts", {})
            if all(Path(path).is_file() and file_identity(path) == saved for path, saved in artifacts.items()) and artifacts:
                return JobArtifacts(actual_job_id, job_dir, job_dir / "source.json", work(job_dir, "audio.wav"),
                                    job_dir / "transcript.json", job_dir / "transcript.md",
                                    job_dir / "execution.json", job_dir / "hierarchical_overview.json")
        # Proteção contra sobrescrita não autorizada
        # next.log é o log do orquestrador (clipforge.next), gravado antes da ingestão: não conta como dado.
        only_logs = job_dir.exists() and all(
            p.is_dir() or p.name.endswith(".log") for p in job_dir.rglob("*"))  # só logs do next (raiz ou _trabalho/logs)
        if job_dir.exists() and not only_logs and not overwrite and not resume:
            raise JobExistsError(
                f"O diretório do job '{job_dir.as_posix()}' já existe e contém dados. "
                f"Use overwrite=True (ou flag --overwrite no CLI) para reprocessar."
            )

        job_dir.mkdir(parents=True, exist_ok=True)

        start_time = datetime.now(timezone.utc)

        # 1. Inspeção técnica da mídia
        inspection = self.inspector.inspect(src, compute_hash=compute_source_hash and not checkpoint.get("source_sha256"))
        if checkpoint.get("source_sha256"):
            inspection.sha256 = checkpoint["source_sha256"]
        checkpoint.update(identity=identity, source_sha256=inspection.sha256, status="running")
        write_json(checkpoint_path, checkpoint)

        # 2. Extração do áudio (16 kHz mono WAV)
        audio_out_path = work(job_dir, "audio.wav")
        audio_out_path.parent.mkdir(parents=True, exist_ok=True)
        if resume and audio_out_path.exists() and checkpoint.get("audio") == file_identity(audio_out_path):
            timeline_mapping = AudioTimelineMapping(**checkpoint["mapping"])
        else:
            _, timeline_mapping = self.audio_extractor.extract(
                source_path=src, output_path=audio_out_path, inspection=inspection, overwrite=True,
            )
            checkpoint.update(audio=file_identity(audio_out_path), mapping=timeline_mapping.to_dict())
            write_json(checkpoint_path, checkpoint)

        # 3. Transcrição local com faster-whisper
        transcription = self.transcriber.transcribe(
            audio_path=audio_out_path,
            mapping=timeline_mapping,
        )

        # 4. Geração da visão hierárquica em blocos para a LLM
        hierarchical_blocks = build_hierarchical_overview(transcription)

        # 5. Persistência dos artefatos
        source_json_path = job_dir / "source.json"
        transcript_json_path = job_dir / "transcript.json"
        transcript_md_path = job_dir / "transcript.md"
        hierarchical_overview_path = job_dir / "hierarchical_overview.json"
        execution_json_path = job_dir / "execution.json"

        # Registrar identidade da fonte e metadados
        src_stat = src.stat()
        source_payload = {
            "source_identity": {
                "path": src.as_posix(),
                "size_bytes": src_stat.st_size,
                "modified_time": datetime.fromtimestamp(src_stat.st_mtime, tz=timezone.utc).isoformat(),
                "sha256": inspection.sha256,
            },
            "inspection": inspection.to_dict(),
            "timeline_mapping": timeline_mapping.to_dict(),
        }
        source_json_path.write_text(
            json.dumps(source_payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        # Gravar transcrição estruturada
        transcript_json_path.write_text(
            json.dumps(transcription.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        # Gravar transcrição legível em Markdown
        transcript_md_path.write_text(
            transcription.to_markdown(title=f"Transcrição Editorial: {src.name}"),
            encoding="utf-8",
        )

        # Gravar visão hierárquica
        hierarchical_overview_path.write_text(
            json.dumps(hierarchical_blocks, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        end_time = datetime.now(timezone.utc)
        elapsed_seconds = (end_time - start_time).total_seconds()

        # Gravar metadados de execução
        execution_payload = {
            "job_id": actual_job_id,
            "created_at": start_time.isoformat(),
            "completed_at": end_time.isoformat(),
            "elapsed_seconds": round(elapsed_seconds, 2),
            "status": "completed",
            "whisper_config": self.transcriber.config.to_dict(),
            "tool_versions": get_runtime_tool_versions(),
            "system": {
                "os": sys.platform,
                "python": sys.version.split()[0],
            },
            "artifacts": {
                "source_json": source_json_path.as_posix(),
                "audio": audio_out_path.as_posix(),
                "transcript_json": transcript_json_path.as_posix(),
                "transcript_md": transcript_md_path.as_posix(),
                "hierarchical_overview": hierarchical_overview_path.as_posix(),
            },
        }
        execution_json_path.write_text(
            json.dumps(execution_payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        paths = [source_json_path, audio_out_path, transcript_json_path, transcript_md_path,
                 hierarchical_overview_path, execution_json_path]
        checkpoint.update(status="completed", artifacts={str(p): file_identity(p) for p in paths})
        write_json(checkpoint_path, checkpoint)

        return JobArtifacts(
            job_id=actual_job_id,
            job_dir=job_dir,
            source_json_path=source_json_path,
            audio_path=audio_out_path,
            transcript_json_path=transcript_json_path,
            transcript_md_path=transcript_md_path,
            execution_json_path=execution_json_path,
            hierarchical_overview_path=hierarchical_overview_path,
        )
