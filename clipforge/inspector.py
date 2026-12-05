"""Módulo de inspeção de mídia baseado em FFprobe do ClipForge.

Valida arquivos de origem, inspeciona streams de áudio e vídeo, detecta VFR
(Variable Frame Rate) e computa offsets temporais e hashes de integridade.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any


class MediaInspectionError(Exception):
    """Exceção levantada em caso de falha na inspeção de mídia."""


def parse_frame_rate(rate_str: str | None) -> float | None:
    """Converte strings fracionárias de frame rate do FFprobe (ex: '30/1', '30000/1001') em float."""
    if not rate_str or rate_str in ("0/0", "N/A"):
        return None
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            den_f = float(den)
            if den_f > 0:
                return float(num) / den_f
        except (ValueError, ZeroDivisionError):
            return None
    try:
        val = float(rate_str)
        return val if val > 0 else None
    except ValueError:
        return None


def detect_vfr(r_rate_str: str | None, avg_rate_str: str | None) -> tuple[bool, str | None]:
    """Detecta indícios de Variable Frame Rate (VFR) comparando r_frame_rate e avg_frame_rate."""
    r_fps = parse_frame_rate(r_rate_str)
    avg_fps = parse_frame_rate(avg_rate_str)

    if r_fps is None or avg_fps is None:
        return False, None

    # Se a diferença entre r_frame_rate e avg_frame_rate for significativa (> 0.05 FPS)
    diff = abs(r_fps - avg_fps)
    if diff > 0.05:
        return (
            True,
            f"VFR detectado: r_frame_rate ({r_fps:.3f} fps) difere de avg_frame_rate ({avg_fps:.3f} fps, delta={diff:.3f})",
        )

    return False, None


def calculate_file_sha256(path: Path | str, chunk_size: int = 65536) -> str:
    """Calcula o hash SHA-256 de um arquivo em streaming com tamanho de bloco configurável."""
    file_path = Path(path).resolve()
    if not file_path.is_file():
        raise MediaInspectionError(f"Arquivo não encontrado para cálculo de hash: {file_path}")

    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest()


@dataclass
class VideoStreamInfo:
    """Informações técnicas de um stream de vídeo inspecionado."""

    index: int
    codec_name: str
    width: int
    height: int
    aspect_ratio: str | None = None
    r_frame_rate: str = "0/0"
    avg_frame_rate: str = "0/0"
    fps: float | None = None
    duration_seconds: float | None = None
    start_time_seconds: float | None = None
    nb_frames: int | None = None
    is_vfr: bool = False
    vfr_reason: str | None = None
    color_primaries: str | None = None
    color_transfer: str | None = None
    color_space: str | None = None
    color_range: str | None = None
    pix_fmt: str | None = None
    bit_depth: int | None = None
    color_profile: str = "ambiguous"
    color_confidence: str = "low"
    color_warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AudioStreamInfo:
    """Informações técnicas de um stream de áudio inspecionado."""

    index: int
    codec_name: str
    sample_rate: int
    channels: int
    channel_layout: str | None = None
    bit_rate: int | None = None
    duration_seconds: float | None = None
    start_time_seconds: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MediaInspection:
    """Resultado abrangente da inspeção técnica da mídia de origem."""

    source_path: str
    size_bytes: int
    sha256: str | None
    format_name: str
    duration_seconds: float
    start_time_seconds: float
    bit_rate: int | None = None
    has_video: bool = False
    has_audio: bool = False
    video_streams: list[VideoStreamInfo] = field(default_factory=list)
    audio_streams: list[AudioStreamInfo] = field(default_factory=list)
    is_vfr_detected: bool = False
    vfr_summary: str | None = None
    audio_start_offset_seconds: float = 0.0

    @property
    def primary_video_stream(self) -> VideoStreamInfo | None:
        return self.video_streams[0] if self.video_streams else None

    @property
    def primary_audio_stream(self) -> AudioStreamInfo | None:
        return self.audio_streams[0] if self.audio_streams else None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        # Assegurar formato serializável
        data["source_path"] = Path(self.source_path).as_posix()
        return data


class MediaInspector:
    """Inspetor reutilizável de arquivos audiovisuais via FFprobe."""

    def __init__(self, ffprobe_binary: str = "ffprobe", timeout_seconds: float = 20.0):
        self.ffprobe_binary = ffprobe_binary
        self.timeout_seconds = timeout_seconds

    def inspect(
        self,
        media_path: Path | str,
        compute_hash: bool = True,
    ) -> MediaInspection:
        """Executa a inspeção completa de um arquivo de mídia no disco."""
        path = Path(media_path).resolve()
        if not path.is_file():
            raise MediaInspectionError(f"Arquivo de mídia não encontrado ou inacessível: {path}")

        try:
            size_bytes = path.stat().st_size
        except OSError as err:
            raise MediaInspectionError(f"Falha ao ler atributos do arquivo {path}: {err}") from err

        cmd = [
            self.ffprobe_binary,
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(path),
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
            raise MediaInspectionError(
                f"Binário '{self.ffprobe_binary}' não foi encontrado no PATH do sistema operacional."
            ) from err
        except subprocess.TimeoutExpired as err:
            raise MediaInspectionError(
                f"FFprobe excedeu o tempo limite de {self.timeout_seconds}s ao inspecionar {path}."
            ) from err
        except Exception as err:
            raise MediaInspectionError(f"Erro inesperado ao executar FFprobe em {path}: {err}") from err

        if res.returncode != 0:
            err_msg = res.stderr.strip() or f"Código de saída: {res.returncode}"
            raise MediaInspectionError(f"FFprobe falhou ao inspecionar {path.name}: {err_msg}")

        try:
            probe_data = json.loads(res.stdout)
        except json.JSONDecodeError as err:
            raise MediaInspectionError(f"Saída do FFprobe não é JSON legível: {err}") from err

        format_info = probe_data.get("format", {})
        streams_info = probe_data.get("streams", [])

        # Duração e tempos de início do container
        duration_str = format_info.get("duration")
        if not duration_str:
            raise MediaInspectionError(f"FFprobe não identificou duração no container de {path.name}.")

        try:
            duration_seconds = float(duration_str)
            if duration_seconds <= 0:
                raise ValueError("Duração deve ser positiva.")
        except ValueError as err:
            raise MediaInspectionError(f"Duração inválida do container ('{duration_str}'): {err}") from err

        container_start_str = format_info.get("start_time", "0.0")
        try:
            container_start_seconds = float(container_start_str) if container_start_str != "N/A" else 0.0
        except ValueError:
            container_start_seconds = 0.0

        bit_rate_str = format_info.get("bit_rate")
        bit_rate = int(bit_rate_str) if bit_rate_str and bit_rate_str.isdigit() else None
        format_name = format_info.get("format_name", "unknown")

        video_streams: list[VideoStreamInfo] = []
        audio_streams: list[AudioStreamInfo] = []
        is_vfr_detected = False
        vfr_reasons: list[str] = []

        for st in streams_info:
            codec_type = st.get("codec_type")
            idx = int(st.get("index", 0))
            codec_name = st.get("codec_name", "unknown")

            st_start_str = st.get("start_time")
            try:
                st_start = float(st_start_str) if st_start_str and st_start_str != "N/A" else None
            except ValueError:
                st_start = None

            st_dur_str = st.get("duration")
            try:
                st_dur = float(st_dur_str) if st_dur_str and st_dur_str != "N/A" else None
            except ValueError:
                st_dur = None

            if codec_type == "video":
                width = int(st.get("width", 0))
                height = int(st.get("height", 0))
                aspect_ratio = st.get("display_aspect_ratio")
                r_rate = st.get("r_frame_rate", "0/0")
                avg_rate = st.get("avg_frame_rate", "0/0")
                fps = parse_frame_rate(avg_rate) or parse_frame_rate(r_rate)

                nb_frames_str = st.get("nb_frames")
                nb_frames = int(nb_frames_str) if nb_frames_str and nb_frames_str.isdigit() else None

                vfr_flag, vfr_desc = detect_vfr(r_rate, avg_rate)
                if vfr_flag:
                    is_vfr_detected = True
                    vfr_reasons.append(vfr_desc or "Taxa de quadros variável detectada")

                from .finishing import classify_color_profile

                color_meta = classify_color_profile(st)
                video_streams.append(
                    VideoStreamInfo(
                        index=idx,
                        codec_name=codec_name,
                        width=width,
                        height=height,
                        aspect_ratio=aspect_ratio,
                        r_frame_rate=r_rate,
                        avg_frame_rate=avg_rate,
                        fps=fps,
                        duration_seconds=st_dur,
                        start_time_seconds=st_start,
                        nb_frames=nb_frames,
                        is_vfr=vfr_flag,
                        vfr_reason=vfr_desc,
                        **color_meta,
                    )
                )

            elif codec_type == "audio":
                sample_rate_str = st.get("sample_rate", "0")
                sample_rate = int(sample_rate_str) if sample_rate_str.isdigit() else 0
                channels = int(st.get("channels", 0))
                channel_layout = st.get("channel_layout")
                st_bitrate_str = st.get("bit_rate")
                st_bitrate = int(st_bitrate_str) if st_bitrate_str and st_bitrate_str.isdigit() else None

                audio_streams.append(
                    AudioStreamInfo(
                        index=idx,
                        codec_name=codec_name,
                        sample_rate=sample_rate,
                        channels=channels,
                        channel_layout=channel_layout,
                        bit_rate=st_bitrate,
                        duration_seconds=st_dur,
                        start_time_seconds=st_start,
                    )
                )

        # Computar offset temporal de áudio em relação ao container
        audio_start_offset = 0.0
        if audio_streams:
            primary_audio = audio_streams[0]
            if primary_audio.start_time_seconds is not None:
                audio_start_offset = primary_audio.start_time_seconds - container_start_seconds

        sha256_hash = calculate_file_sha256(path) if compute_hash else None

        return MediaInspection(
            source_path=path.as_posix(),
            size_bytes=size_bytes,
            sha256=sha256_hash,
            format_name=format_name,
            duration_seconds=duration_seconds,
            start_time_seconds=container_start_seconds,
            bit_rate=bit_rate,
            has_video=len(video_streams) > 0,
            has_audio=len(audio_streams) > 0,
            video_streams=video_streams,
            audio_streams=audio_streams,
            is_vfr_detected=is_vfr_detected,
            vfr_summary="; ".join(vfr_reasons) if vfr_reasons else None,
            audio_start_offset_seconds=audio_start_offset,
        )
