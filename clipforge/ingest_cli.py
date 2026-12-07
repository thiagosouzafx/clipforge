"""Ponto de entrada de linha de comando para ingestão e transcrição do ClipForge.

Permite executar inspeção de mídia, extração de áudio e transcrição local com faster-whisper.
"""

from __future__ import annotations

from .jobpaths import work
import argparse
import json
from pathlib import Path
import sys
from contextlib import redirect_stdout, redirect_stderr, nullcontext
from typing import Any

from clipforge.audio import AudioExtractor, AudioExtractionError
from clipforge.ingest_url import download_url_source
from clipforge.inspector import MediaInspector, MediaInspectionError
from clipforge.job import IngestionJobRunner, JobError, JobExistsError
from clipforge.pack_transcripts import write_takes_packed_for_job
from clipforge.transcriber import ParakeetConfig, WhisperConfig, WhisperTranscriber, create_transcriber, TranscriptionError


def main(argv: list[str] | None = None) -> int:
    """Função principal da CLI de ingestão e transcrição."""
    parser = argparse.ArgumentParser(
        prog="ingest",
        description=(
            "ClipForge Ingest & Transcription CLI:\n"
            "Inspeciona arquivos audiovisuais com FFprobe, extrai áudio mono 16 kHz com FFmpeg\n"
            "e gera transcrição local com faster-whisper (CPU / int8 por padrão).\n"
            "Organiza artefatos em diretórios independentes de jobs sem tocar no original."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--input",
        "-i",
        required=True,
        help="Caminho do arquivo de vídeo ou áudio de origem.",
    )
    parser.add_argument(
        "--job-id",
        "-j",
        default=None,
        help="Identificador customizado do job (opcional, gerado automaticamente se omitido).",
    )
    parser.add_argument(
        "--jobs-dir",
        default="jobs",
        help="Diretório-raiz onde os jobs serão criados (padrão: 'jobs').",
    )
    parser.add_argument(
        "--backend",
        default="auto",
        choices=["auto", "parakeet", "whisper"],
        help="Motor de transcrição: 'parakeet' (Parakeet v3 ONNX), 'whisper' ou 'auto' (prefere Parakeet se disponível).",
    )
    parser.add_argument(
        "--model",
        "-m",
        default="small",
        help="Tamanho do modelo faster-whisper quando --backend whisper (padrão: 'small').",
    )
    parser.add_argument(
        "--device",
        default="cpu",
        choices=["cpu", "cuda", "auto"],
        help="Dispositivo de computação (padrão: 'cpu').",
    )
    parser.add_argument(
        "--provider",
        default="auto",
        choices=["auto", "cuda", "cpu"],
        help="Parakeet: 'auto' usa CUDA se o build/GPU suportar (testado na carga), senão CPU.",
    )
    parser.add_argument(
        "--second-listen",
        action="store_true",
        help="Parakeet: re-transcreve pausas curtas (comportamento antigo; tende a duplicar palavras e inventar inglês).",
    )
    parser.add_argument(
        "--compute-type",
        default="int8",
        help="Precisão aritmética do ctranslate2 (padrão: 'int8').",
    )
    parser.add_argument(
        "--language",
        "-l",
        default=None,
        help="Código de idioma da fala (ex: 'pt', 'en'; deixe omitido ou 'auto' para auto-detecção).",
    )
    parser.add_argument(
        "--model-dir",
        default="models/whisper",
        help="Diretório de cache dos pesos do modelo (padrão: 'models/whisper').",
    )
    parser.add_argument(
        "--no-word-timestamps",
        action="store_true",
        help="Desativa alinhamento fino por palavra.",
    )
    parser.add_argument(
        "--vad-filter",
        action="store_true",
        help="Ativa filtro de atividade vocal (VAD).",
    )
    parser.add_argument(
        "--no-hash",
        action="store_true",
        help="Pula o cálculo do hash SHA-256 completo da mídia de origem.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Autoriza explicitamente a sobrescrita de um job pré-existente.",
    )
    parser.add_argument(
        "--inspect-only",
        action="store_true",
        help="Executa apenas a inspeção técnica de mídia e exibe os metadados.",
    )
    parser.add_argument(
        "--extract-audio-only",
        action="store_true",
        help="Executa a inspeção e extrai o áudio sem disparar o transcritor.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emite saída final em formato JSON estruturado na saída padrão.",
    )

    parser.add_argument("--section", default=None, help="Intervalo START-END opcional quando --input for uma URL (ex.: 12:00-25:30).")
    parser.add_argument("--max-height", type=int, default=1080, help="Altura máxima ao baixar vídeo por URL (padrão: 1080).")
    parser.add_argument("--resume", action="store_true", help="Retoma um job com checkpoint compatível sem repetir etapas válidas.")
    args = parser.parse_args(argv)
    if args.resume and args.overwrite:
        parser.error("Use --resume ou --overwrite, separadamente.")

    raw_input = str(args.input).strip()
    if raw_input.startswith(("http://", "https://")):
        dl_dir = Path(args.jobs_dir) / "_downloads" / (args.job_id or "url_source")
        dl_res = download_url_source(raw_input, dl_dir, max_height=args.max_height, section=args.section)
        src_path = Path(dl_res["path"])
    else:
        src_path = Path(raw_input)
    if not src_path.is_file():
        sys.stderr.write(f"[ERRO OPERACIONAL] Arquivo de origem não encontrado: {args.input}\n")
        return 2

    # Modo somente inspeção
    if args.inspect_only:
        try:
            inspector = MediaInspector()
            inspection = inspector.inspect(src_path, compute_hash=not args.no_hash)
            if args.json:
                print(json.dumps(inspection.to_dict(), indent=2, ensure_ascii=False))
            else:
                print(f"[INSPEÇÃO] Arquivo: {inspection.source_path}")
                print(f"  Duração: {inspection.duration_seconds:.2f}s | Formato: {inspection.format_name}")
                print(f"  Tamanho: {inspection.size_bytes} bytes | Hash: {inspection.sha256 or 'N/A'}")
                print(f"  Streams de vídeo: {len(inspection.video_streams)}")
                for vs in inspection.video_streams:
                    vfr_info = f" (VFR: {vs.vfr_reason})" if vs.is_vfr else " (CFR)"
                    print(f"    - [{vs.index}] {vs.codec_name} {vs.width}x{vs.height} @ {vs.fps or 0:.2f} fps{vfr_info}")
                print(f"  Streams de áudio: {len(inspection.audio_streams)}")
                for as_ in inspection.audio_streams:
                    print(f"    - [{as_.index}] {as_.codec_name} {as_.sample_rate} Hz, {as_.channels} canais")
                print(f"  Offset áudio/container: {inspection.audio_start_offset_seconds:.4f}s")
            return 0
        except MediaInspectionError as err:
            sys.stderr.write(f"[ERRO INSPEÇÃO] {err}\n")
            return 1

    # Modo extração de áudio apenas
    if args.extract_audio_only:
        try:
            inspector = MediaInspector()
            inspection = inspector.inspect(src_path, compute_hash=not args.no_hash)
            output_dir = Path(args.jobs_dir) / (args.job_id or "audio_extracted")
            out_audio = work(output_dir, "audio.wav")
            out_audio.parent.mkdir(parents=True, exist_ok=True)
            extractor = AudioExtractor()
            _, mapping = extractor.extract(
                src_path,
                out_audio,
                inspection=inspection,
                overwrite=args.overwrite,
            )
            if args.json:
                print(json.dumps(mapping.to_dict(), indent=2, ensure_ascii=False))
            else:
                print(f"[ÁUDIO EXTRAÍDO] {out_audio.as_posix()}")
                print(f"  Offset temporal: {mapping.time_offset_seconds:.4f}s")
            return 0
        except (MediaInspectionError, AudioExtractionError, FileExistsError) as err:
            sys.stderr.write(f"[ERRO EXTRAÇÃO] {err}\n")
            return 1

    # Modo padrão: Pipeline completa (inspeção + áudio + transcrição + job artifacts)
    whisper_cfg = WhisperConfig(
        model_size=args.model,
        device=args.device,
        compute_type=args.compute_type,
        language=args.language,
        word_timestamps=not args.no_word_timestamps,
        model_dir=args.model_dir,
        vad_filter=args.vad_filter,
    )
    parakeet_cfg = ParakeetConfig(
        language=args.language or "pt",
        provider=args.provider,
        second_listen=args.second_listen,
    )

    runner = IngestionJobRunner(
        jobs_root_dir=args.jobs_dir,
        transcriber=create_transcriber(args.backend, whisper_config=whisper_cfg, parakeet_config=parakeet_cfg),
    )

    try:
        log_path = runner.jobs_root_dir / ".logs" / f"{src_path.stem[:40]}-ingestion.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as log:
            with redirect_stdout(log) if args.json else nullcontext():
                with redirect_stderr(log) if args.json else nullcontext():
                    artifacts = runner.run(
                        source_path=src_path, job_id=args.job_id, overwrite=args.overwrite,
                        compute_source_hash=not args.no_hash, resume=args.resume,
                    )
                    takes_packed = None
                    if artifacts.transcript_json_path and Path(artifacts.transcript_json_path).is_file():
                        takes_packed = write_takes_packed_for_job(artifacts.job_dir)

        if args.json:
            payload = {**artifacts.to_dict(), "log": str(log_path)}
            if takes_packed is not None:
                payload["takes_packed"] = takes_packed.as_posix()
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(f"[SUCESSO] Ingestão e transcrição concluídas para '{src_path.name}'.")
            print(f"Job ID: {artifacts.job_id}")
            print(f"Diretório do Job: {artifacts.job_dir.as_posix()}")
            print("Artefatos gerados:")
            print(f"  - Metadados: {artifacts.source_json_path.name}")
            print(f"  - Áudio 16kHz: {artifacts.audio_path.name}")
            print(f"  - Transcrição JSON: {artifacts.transcript_json_path.name}")
            print(f"  - Transcrição MD: {artifacts.transcript_md_path.name}")
            print(f"  - Visão Hierárquica: {artifacts.hierarchical_overview_path.name}")
            if takes_packed is not None:
                print(f"  - Takes Acústicos: {takes_packed.name}")
            print(f"  - Execução: {artifacts.execution_json_path.name}")
        return 0

    except JobExistsError as err:
        sys.stderr.write(f"[BLOQUEADO - JOB JÁ EXISTE] {err}\n")
        return 1
    except (JobError, MediaInspectionError, AudioExtractionError, TranscriptionError) as err:
        sys.stderr.write(f"[FALHA DE PROCESSAMENTO] {err}\n")
        return 1
    except Exception as err:
        sys.stderr.write(f"[ERRO INESPERADO] {err}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
