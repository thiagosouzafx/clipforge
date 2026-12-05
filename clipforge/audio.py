"""Módulo de extração de áudio e mapeamento temporal do ClipForge.

Converte faixas de áudio para formato 16 kHz mono PCM s16le para ASR (Whisper),
preservando e registrando o mapeamento de timestamps com a mídia de origem.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import subprocess
from typing import Any

from clipforge.inspector import MediaInspection, MediaInspector, MediaInspectionError


class AudioExtractionError(Exception):
    """Exceção levantada em caso de falha na extração de áudio."""


@dataclass
class AudioTimelineMapping:
    """Mapeamento bidirecional de timestamps entre áudio extraído e mídia de origem."""

    container_start_time_seconds: float
    audio_stream_start_time_seconds: float
    time_offset_seconds: float
    sample_rate: int
    channels: int
    extracted_audio_path: str

    def transcript_to_source_time(self, transcript_seconds: float) -> float:
        """Converte um timestamp relativo do áudio transcrito para a linha de tempo da fonte."""
        return round(transcript_seconds + self.time_offset_seconds, 4)

    def source_to_transcript_time(self, source_seconds: float) -> float:
        """Converte um timestamp da mídia original para o tempo relativo do áudio transcrito."""
        return round(source_seconds - self.time_offset_seconds, 4)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["extracted_audio_path"] = Path(self.extracted_audio_path).as_posix()
        return data


class AudioExtractor:
    """Extrai áudio da mídia original via FFmpeg sem `shell=True` e com timeouts seguros."""

    def __init__(
        self,
        ffmpeg_binary: str = "ffmpeg",
        target_sample_rate: int = 16000,
        target_channels: int = 1,
        timeout_seconds: float = 300.0,
    ):
        self.ffmpeg_binary = ffmpeg_binary
        self.target_sample_rate = target_sample_rate
        self.target_channels = target_channels
        self.timeout_seconds = timeout_seconds

    def extract(
        self,
        source_path: Path | str,
        output_path: Path | str,
        inspection: MediaInspection | None = None,
        overwrite: bool = True,
    ) -> tuple[Path, AudioTimelineMapping]:
        """Extrai o fluxo de áudio para arquivo WAV 16 kHz mono (PCM s16le).

        Retorna o caminho do áudio extraído e o objeto de mapeamento temporal.
        """
        src = Path(source_path).resolve()
        dst = Path(output_path).resolve()

        if not src.is_file():
            raise AudioExtractionError(f"Arquivo de origem não encontrado: {src}")

        if dst.exists() and not overwrite:
            raise FileExistsError(f"Arquivo de áudio de destino já existe e overwrite=False: {dst}")

        dst.parent.mkdir(parents=True, exist_ok=True)

        # Se a inspeção não foi fornecida, realiza a inspeção preliminar
        if inspection is None:
            inspector = MediaInspector()
            inspection = inspector.inspect(src, compute_hash=False)

        if not inspection.has_audio:
            raise AudioExtractionError(f"A mídia '{src.name}' não contém stream de áudio identificável.")

        # Comando seguro com lista de argumentos (sem shell=True)
        # Não usa '-c copy' para garantir decodificação e reamostragem PCM exatas
        cmd = [
            self.ffmpeg_binary,
            "-y" if overwrite else "-n",
            "-i",
            str(src),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            str(self.target_sample_rate),
            "-ac",
            str(self.target_channels),
            str(dst),
        ]

        try:
            res = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_seconds,
                check=False,
            )
        except FileNotFoundError as err:
            raise AudioExtractionError(
                f"Binário '{self.ffmpeg_binary}' não encontrado no PATH do sistema operacional."
            ) from err
        except subprocess.TimeoutExpired as err:
            raise AudioExtractionError(
                f"FFmpeg excedeu o tempo limite ({self.timeout_seconds}s) ao extrair áudio de {src.name}."
            ) from err
        except Exception as err:
            raise AudioExtractionError(f"Erro inesperado ao executar FFmpeg em {src}: {err}") from err

        if res.returncode != 0:
            err_msg = res.stderr.strip() or f"Código de saída: {res.returncode}"
            raise AudioExtractionError(f"FFmpeg falhou ao extrair áudio de {src.name}: {err_msg}")

        if not dst.is_file() or dst.stat().st_size == 0:
            raise AudioExtractionError(f"Arquivo de áudio extraído está vazio ou não foi criado: {dst}")

        # Computar o offset temporal da extração
        container_start = inspection.start_time_seconds
        primary_audio = inspection.primary_audio_stream
        audio_stream_start = (
            primary_audio.start_time_seconds
            if (primary_audio and primary_audio.start_time_seconds is not None)
            else container_start
        )

        # O offset representa a diferença temporal da trilha de áudio em relação ao tempo do container
        time_offset = audio_stream_start - container_start

        mapping = AudioTimelineMapping(
            container_start_time_seconds=container_start,
            audio_stream_start_time_seconds=audio_stream_start,
            time_offset_seconds=round(time_offset, 4),
            sample_rate=self.target_sample_rate,
            channels=self.target_channels,
            extracted_audio_path=dst.as_posix(),
        )

        return dst, mapping
