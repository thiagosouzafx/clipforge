"""Módulo de transcrição local baseada em faster-whisper do ClipForge.

Execução local com configuração declarativa, suporte a timestamps por segmento
e palavra, mapeamento temporal com a fonte e estruturação para leitura da LLM.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Callable
import wave

import numpy as np

from clipforge.audio import AudioTimelineMapping


def _patch_pyav_compatibility() -> None:
    """Garante compatibilidade entre versões recentes do PyAV (>=14.0) e faster-whisper.

    Versões mais recentes do PyAV removeram o parâmetro `metadata_errors` em `av.open()`,
    mas o faster-whisper (<=1.2.1) ainda o passa na função `decode_audio`.
    """
    try:
        import av  # type: ignore

        orig_open = av.open
        if not getattr(orig_open, "_clipforge_patched", False):

            def safe_av_open(*args: Any, **kwargs: Any) -> Any:
                kwargs.pop("metadata_errors", None)
                return orig_open(*args, **kwargs)

            safe_av_open._clipforge_patched = True  # type: ignore
            av.open = safe_av_open
    except (ImportError, AttributeError):
        pass


_patch_pyav_compatibility()


def _ensure_cuda_runtime_loaded() -> None:
    """Carrega bibliotecas CUDA essenciais (cublasLt, cublas, cudart) no Windows se disponíveis."""
    if sys.platform != "win32":
        return
    import ctypes

    search_dirs = [
        Path("models/cuda-runtime").resolve(),
        Path(__file__).resolve().parent.parent / "models" / "cuda-runtime",
    ]
    dll_order = [
        "nvidia/cuda_runtime/bin/cudart64_12.dll",
        "nvidia/cuda_nvrtc/bin/nvrtc64_120_0.dll",
        "nvidia/cublas/bin/cublasLt64_12.dll",
        "nvidia/cublas/bin/cublas64_12.dll",
    ]
    for root in search_dirs:
        if root.is_dir():
            for rel_dll in dll_order:
                dll_path = root / rel_dll
                if dll_path.is_file():
                    try:
                        ctypes.CDLL(str(dll_path))
                    except Exception:
                        pass
            break


def _nvidia_dll_dirs() -> list[Path]:
    """Pastas bin das DLLs CUDA (pacotes nvidia-* da venv e models/cuda-runtime)."""
    roots = [Path("models/cuda-runtime").resolve(), Path(__file__).resolve().parent.parent / "models" / "cuda-runtime"]
    try:
        import nvidia  # type: ignore  # pacote-namespace dos wheels nvidia-*-cu12

        roots += [Path(p).parent for p in nvidia.__path__]
    except ImportError:
        pass
    dirs: list[Path] = []
    for root in roots:
        for d in root.glob("nvidia/*/bin"):
            if d.is_dir() and d not in dirs:
                dirs.append(d)
    return dirs


def _gpu_driver_present() -> bool:
    import ctypes

    names = {"win32": ["nvcuda.dll"], "linux": ["libcuda.so.1", "libcuda.so"]}.get(sys.platform, [])
    for name in names:
        try:
            ctypes.CDLL(name)
            return True
        except OSError:
            continue
    return False


def resolve_parakeet_provider(requested: str = "auto") -> str:
    """'cuda' só se pedido/auto, houver driver NVIDIA, build CUDA do sherpa-onnx e (no Windows) cuDNN 9.

    Em Mac ou máquinas sem GPU NVIDIA cai em 'cpu'. Com 'cuda' explícito e algo faltando, levanta erro.
    """
    req = (requested or "auto").lower()
    if req == "cpu":
        return "cpu"
    problems: list[str] = []
    if not _gpu_driver_present():
        problems.append("driver NVIDIA ausente")
    try:
        import sherpa_onnx

        lib = Path(sherpa_onnx.__file__).parent / "lib"
        if not any(lib.glob("*onnxruntime_providers_cuda*")):
            problems.append("sherpa-onnx sem build CUDA (instale sherpa-onnx==<v>+cuda12.cudnn9)")
    except ImportError:
        problems.append("sherpa-onnx não instalado")
    if sys.platform == "win32" and not problems:
        dirs = _nvidia_dll_dirs()
        for d in dirs:
            os.add_dll_directory(str(d))
        os.environ["PATH"] = os.pathsep.join([str(d) for d in dirs] + [os.environ.get("PATH", "")])
        if not any(any(d.glob("cudnn64_*.dll")) for d in dirs):
            problems.append("cuDNN ausente (veja requirements.lock: nvidia-cudnn-cu11 e afins)")
    if not problems:
        return "cuda"
    if req == "cuda":
        raise TranscriptionError("Parakeet em CUDA indisponível: " + "; ".join(problems))
    return "cpu"


class TranscriptionError(Exception):
    """Exceção levantada em caso de falha no processo de transcrição."""


@dataclass
class WordTimestamp:
    """Metadados de uma palavra alinhada temporalmente."""

    word: str
    start: float
    end: float
    probability: float
    source_start: float
    source_end: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SegmentTimestamp:
    """Segmento de fala transcrito com timestamps e palavras associadas."""

    id: int
    start: float
    end: float
    source_start: float
    source_end: float
    text: str
    avg_logprob: float
    no_speech_prob: float
    words: list[WordTimestamp] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TranscriptionResult:
    """Resultado estruturado e canônico da transcrição de áudio."""

    language: str
    language_probability: float
    duration_seconds: float
    segments: list[SegmentTimestamp] = field(default_factory=list)
    words_count: int = 0
    tool_versions: dict[str, str] = field(default_factory=dict)
    timeline_mapping: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_markdown(self, title: str = "Transcrição Editorial") -> str:
        """Gera representação legível em Markdown para leitura e revisão humana."""
        lines = [
            f"# {title}",
            "",
            f"- **Idioma detectado:** `{self.language}` (probabilidade: {self.language_probability:.2%})",
            f"- **Duração do áudio:** `{self.duration_seconds:.2f}s`",
            f"- **Total de segmentos:** `{len(self.segments)}`",
            f"- **Total de palavras:** `{self.words_count}`",
            "",
            "## Segmentos Transcritos",
            "",
        ]

        for seg in self.segments:
            start_m, start_s = divmod(seg.source_start, 60)
            start_h, start_m = divmod(start_m, 60)
            end_m, end_s = divmod(seg.source_end, 60)
            end_h, end_m = divmod(end_m, 60)

            time_str = (
                f"[{int(start_h):02d}:{int(start_m):02d}:{start_s:05.2f} -> "
                f"{int(end_h):02d}:{int(end_m):02d}:{end_s:05.2f}]"
            )
            conf_str = f"*(confiança: logprob={seg.avg_logprob:.2f}, no_speech={seg.no_speech_prob:.2f})*"
            lines.append(f"### {time_str}")
            lines.append(f"{seg.text.strip()}")
            lines.append(f"{conf_str}")
            lines.append("")

        return "\n".join(lines)


@dataclass
class WhisperConfig:
    """Configuração declarativa para o motor faster-whisper."""

    model_size: str = "small"
    device: str = "cpu"
    compute_type: str = "int8"
    language: str | None = None
    beam_size: int = 5
    word_timestamps: bool = True
    model_dir: str | Path = "models/whisper"
    vad_filter: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["model_dir"] = Path(self.model_dir).as_posix()
        return data


def get_runtime_tool_versions() -> dict[str, str]:
    """Obtém as versões das bibliotecas instaladas no ambiente de execução."""
    versions = {
        "python": sys.version.split()[0],
    }
    for pkg in ("faster-whisper", "ctranslate2", "tokenizers", "onnxruntime", "sherpa-onnx"):
        try:
            versions[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            versions[pkg] = "not_installed"
    return versions


PARAKEET_REQUIRED_FILES = (
    "encoder.int8.onnx",
    "decoder.int8.onnx",
    "joiner.int8.onnx",
    "tokens.txt",
)


def resolve_parakeet_model_dir(explicit: Path | str | None = None) -> Path | None:
    """Localiza os pesos locais do Parakeet TDT 0.6B v3 INT8 dentro do projeto."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_dir = os.environ.get("CLIPFORGE_PARAKEET_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.extend([
        Path("models/parakeet-tdt-0.6b-v3-int8").resolve(),
        Path(__file__).resolve().parent.parent / "models" / "parakeet-tdt-0.6b-v3-int8",
    ])
    for cand in candidates:
        if cand.is_dir() and all((cand / f).is_file() for f in PARAKEET_REQUIRED_FILES):
            return cand.resolve()
    return None


def is_parakeet_available(explicit_dir: Path | str | None = None) -> bool:
    """Retorna True se sherpa-onnx e os pesos locais Parakeet v3 estão disponíveis."""
    if resolve_parakeet_model_dir(explicit_dir) is None:
        return False
    try:
        import sherpa_onnx  # noqa: F401
        return True
    except ImportError:
        return False


@dataclass
class ParakeetConfig:
    """Configuração declarativa para Parakeet TDT 0.6B v3 INT8 via sherpa-onnx."""

    model_dir: str | Path = "models/parakeet-tdt-0.6b-v3-int8"
    language: str | None = "pt"
    threads: int = 0
    chunk_target_s: float = 60.0
    chunk_ceiling_s: float = 600.0
    # Segunda escuta: re-transcreve pausas curtas isoladas. Desligada por padrão (07/12/2026): num trecho real
    # de culto ela só acrescentou palavras repetidas ("você Você.") e inglês inventado ("Yeah.", "Thank you.").
    second_listen: bool = False
    provider: str = "auto"  # auto | cuda | cpu (auto = cuda se disponível, senão cpu)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["model_dir"] = Path(self.model_dir).as_posix()
        data["backend"] = "parakeet-tdt-0.6b-v3-int8"
        return data


def is_model_cached(model_size: str, model_dir: Path | str) -> bool:
    """Verifica se os pesos do modelo parecem já estar baixados no diretório de cache."""
    cache_path = Path(model_dir).resolve()
    if not cache_path.is_dir():
        return False

    # Procura diretórios padrão criados pelo Hugging Face Hub (ex: models--Systran--faster-whisper-small)
    pattern = f"*{model_size}*"
    matches = list(cache_path.glob(pattern))
    for m in matches:
        if m.is_dir() and any(m.iterdir()):
            return True
        if m.is_file():
            return True
    return False


class WhisperTranscriber:
    """Transcritor local baseado em faster-whisper com mapeamento temporal e emissão estruturada."""

    def __init__(
        self,
        config: WhisperConfig | None = None,
        model_loader: Callable[..., Any] | None = None,
        notice_callback: Callable[[str], None] | None = None,
    ):
        self.config = config or WhisperConfig()
        self.model_loader = model_loader
        self.notice_callback = notice_callback or print
        self._model = None

    def _ensure_model_loaded(self) -> Any:
        """Carrega o modelo WhisperModel, emitindo aviso caso seja necessário download."""
        if self._model is not None:
            return self._model

        # Se um loader customizado/mock foi fornecido (ex: em testes)
        if self.model_loader is not None:
            self._model = self.model_loader(self.config)
            return self._model

        cache_dir = Path(self.config.model_dir).resolve()
        cache_dir.mkdir(parents=True, exist_ok=True)

        cached = is_model_cached(self.config.model_size, cache_dir)
        if not cached:
            msg = (
                f"[AVISO IMPORTANTE - DOWNLOAD DE PESOS]\n"
                f"Os pesos do modelo '{self.config.model_size}' do faster-whisper não foram encontrados no cache local "
                f"({cache_dir.as_posix()}).\n"
                f"A primeira utilização realizará o download automático dos pesos via Hugging Face Hub "
                f"(aproximadamente 460 MB para o modelo 'small').\n"
                f"Certifique-se de possuir conexão à internet estável."
            )
            self.notice_callback(msg)

        try:
            if self.config.device == "cuda":
                _ensure_cuda_runtime_loaded()
            from faster_whisper import WhisperModel

            self._model = WhisperModel(
                model_size_or_path=self.config.model_size,
                device=self.config.device,
                compute_type=self.config.compute_type,
                download_root=str(cache_dir),
            )
            return self._model
        except Exception as err:
            raise TranscriptionError(
                f"Falha ao carregar o modelo faster-whisper '{self.config.model_size}': {err}"
            ) from err

    def transcribe(
        self,
        audio_path: Path | str,
        mapping: AudioTimelineMapping | None = None,
    ) -> TranscriptionResult:
        """Transcreve o arquivo de áudio e aplica o mapeamento temporal para a linha de tempo da fonte."""
        audio_file = Path(audio_path).resolve()
        if not audio_file.is_file():
            raise TranscriptionError(f"Arquivo de áudio não encontrado para transcrição: {audio_file}")

        model = self._ensure_model_loaded()

        # Determinar idioma ('auto' ou None faz auto-detecção)
        lang = self.config.language
        if lang and lang.lower() == "auto":
            lang = None

        try:
            segments_gen, info = model.transcribe(
                str(audio_file),
                language=lang,
                word_timestamps=self.config.word_timestamps,
                beam_size=self.config.beam_size,
                vad_filter=self.config.vad_filter,
            )
        except Exception as err:
            raise TranscriptionError(f"Erro durante a execução do faster-whisper em {audio_file.name}: {err}") from err

        offset = mapping.time_offset_seconds if mapping else 0.0

        segments: list[SegmentTimestamp] = []
        total_words = 0

        for idx, seg in enumerate(segments_gen):
            if idx % 25 == 0:
                print(
                    f"[FASTER-WHISPER] Progresso: segmento {idx:04d} | áudio {seg.start:.1f}s -> {seg.end:.1f}s | {seg.text[:50]}...",
                    file=sys.stderr,
                    flush=True,
                )
            # Conversão dos timestamps para a timeline da fonte
            seg_source_start = round(seg.start + offset, 4)
            seg_source_end = round(seg.end + offset, 4)

            words: list[WordTimestamp] = []
            if getattr(seg, "words", None):
                for w in seg.words:
                    w_source_start = round(w.start + offset, 4)
                    w_source_end = round(w.end + offset, 4)
                    words.append(
                        WordTimestamp(
                            word=w.word,
                            start=round(w.start, 4),
                            end=round(w.end, 4),
                            probability=round(float(getattr(w, "probability", 1.0)), 4),
                            source_start=w_source_start,
                            source_end=w_source_end,
                        )
                    )
            total_words += len(words)

            segments.append(
                SegmentTimestamp(
                    id=idx,
                    start=round(seg.start, 4),
                    end=round(seg.end, 4),
                    source_start=seg_source_start,
                    source_end=seg_source_end,
                    text=seg.text.strip(),
                    avg_logprob=round(float(getattr(seg, "avg_logprob", 0.0)), 4),
                    no_speech_prob=round(float(getattr(seg, "no_speech_prob", 0.0)), 4),
                    words=words,
                )
            )

        detected_lang = getattr(info, "language", self.config.language or "unknown")
        lang_prob = float(getattr(info, "language_probability", 1.0))
        audio_duration = float(getattr(info, "duration", 0.0))

        tool_versions = get_runtime_tool_versions()

        return TranscriptionResult(
            language=detected_lang,
            language_probability=round(lang_prob, 4),
            duration_seconds=round(audio_duration, 4),
            segments=segments,
            words_count=total_words,
            tool_versions=tool_versions,
            timeline_mapping=mapping.to_dict() if mapping else {"time_offset_seconds": 0.0},
        )


def _load_pcm_16k_mono(audio_file: Path) -> tuple[np.ndarray, int]:
    """Carrega PCM float32 mono 16 kHz (via wave rápido para WAV 16k, ou FFmpeg)."""
    if audio_file.suffix.lower() == ".wav":
        try:
            with wave.open(str(audio_file), "rb") as wf:
                if wf.getnchannels() == 1 and wf.getframerate() == 16000 and wf.getsampwidth() == 2:
                    raw = wf.readframes(wf.getnframes())
                    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0, 16000
        except wave.Error:
            pass
    proc = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-nostats", "-v", "error", "-i", str(audio_file),
            "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-f", "s16le", "-",
        ],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise TranscriptionError(f"Falha ao ler áudio 16 kHz para Parakeet em {audio_file.name}")
    raw_bytes = proc.stdout[: len(proc.stdout) - (len(proc.stdout) % 2)]
    return np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0, 16000


def _analysis_gain_db(pcm: np.ndarray, sr: int) -> float:
    """Ganho somente para análise em gravações baixas (-43 dB -> -20 dB alvo)."""
    win = max(1, int(sr * 0.05))
    n = pcm.size // win
    if n < 20:
        return 0.0
    rms = np.sqrt((pcm[: n * win].reshape(n, win).astype(np.float64) ** 2).mean(axis=1))
    levels = 20.0 * np.log10(np.maximum(rms, 1e-9))
    speech_p90 = float(np.percentile(levels, 90))
    peak_p99 = float(np.percentile(levels, 99))
    gain = min(-20.0 - speech_p90, -10.0 - peak_p99, 30.0)
    return float(gain) if gain >= 6.0 else 0.0


def _silence_split_pieces(
    audio_file: Path,
    duration: float,
    gain_db: float,
    target_s: float = 60.0,
    ceiling_s: float = 600.0,
) -> list[tuple[float, float]]:
    if duration <= 0:
        return []
    gain_flt = f"volume={gain_db:.1f}dB," if gain_db > 0 else ""
    proc = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-nostats", "-i", str(audio_file),
            "-map", "0:a:0", "-af", f"{gain_flt}silencedetect=noise=-32dB:d=0.25",
            "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    silences: list[tuple[float, float]] = []
    cur_s: float | None = None
    for m in re.finditer(r"silence_(start|end):\s*(-?\d+(?:\.\d+)?)", proc.stderr or ""):
        val = float(m.group(2))
        if m.group(1) == "start":
            cur_s = val
        elif cur_s is not None:
            silences.append((cur_s, val))
            cur_s = None

    points = [0.0]
    while duration - points[-1] > target_s * 1.5:
        s0 = points[-1]
        limit = min(s0 + ceiling_s, s0 + target_s * 1.5)
        cands = [(a + b) / 2.0 for a, b in silences if s0 + target_s * 0.5 <= (a + b) / 2.0 <= limit]
        points.append(min(cands, key=lambda t: abs(t - (s0 + target_s))) if cands else min(s0 + target_s, duration))
    points.append(duration)
    return [(a, b) for a, b in zip(points, points[1:]) if b > a]


# O Parakeet v3 não aceita fixar o idioma (ele detecta sozinho) e, em hesitações e trechos curtos, escreve em inglês.
# Estes nunca são fala em português e saem sempre. "um", "ah" e "é" são palavras daqui: não entram.
_ALWAYS_NOISE = re.compile(r"(u+h+|uhm+|umm+|hm+|mm+|mhm+|mm-?hmm+|uh-?huh|yeah|yep|okay)")
# Só saem quando surgem na segunda escuta (lacunas curtas sem contexto), onde o inglês é invenção.
_GAP_NOISE = frozenset("oh yes so and the you i it is that well know like right".split())


def _drop_noise(words: list[dict[str, Any]], extra: frozenset[str] = frozenset()) -> list[dict[str, Any]]:
    """Remove grunhidos/inglês espúrio, preservando a pontuação de fim de frase na palavra anterior."""
    kept: list[dict[str, Any]] = []
    for w in words:
        bare = w["text"].strip(" .,!?…\"'-").lower()
        if not (_ALWAYS_NOISE.fullmatch(bare) or bare in extra):
            kept.append(w)
        elif kept and w["text"][-1] in ".!?" and kept[-1]["text"][-1] not in ".!?":
            kept[-1] = {**kept[-1], "text": kept[-1]["text"].rstrip(",") + w["text"][-1]}
    return kept


class ParakeetTranscriber:
    """Transcritor local Parakeet TDT 0.6B v3 INT8 (sherpa-onnx) com cortes em silêncio e second listen."""

    FRAME_S = 0.08  # 8x subsampling @ 10ms = 80ms

    def __init__(
        self,
        config: ParakeetConfig | None = None,
        recognizer_loader: Callable[[ParakeetConfig, Path], Any] | None = None,
    ) -> None:
        self.config = config or ParakeetConfig()
        self.recognizer_loader = recognizer_loader
        self._rec: Any = None

    def _ensure_recognizer(self) -> Any:
        if self._rec is not None:
            return self._rec
        md = resolve_parakeet_model_dir(self.config.model_dir)
        if md is None:
            raise TranscriptionError(
                f"Pesos do Parakeet v3 não encontrados em '{self.config.model_dir}' ou 'models/parakeet-tdt-0.6b-v3-int8'."
            )
        if self.recognizer_loader is not None:
            self._rec = self.recognizer_loader(self.config, md)
            return self._rec
        try:
            import sherpa_onnx
        except ImportError as err:
            raise TranscriptionError("sherpa-onnx não instalado na .venv do ClipForge.") from err
        threads = self.config.threads if self.config.threads > 0 else max(2, min(8, (os.cpu_count() or 4)))
        def build(provider: str) -> Any:
            return sherpa_onnx.OfflineRecognizer.from_transducer(
                provider=provider,
                encoder=str(md / "encoder.int8.onnx"),
                decoder=str(md / "decoder.int8.onnx"),
                joiner=str(md / "joiner.int8.onnx"),
                tokens=str(md / "tokens.txt"),
                num_threads=threads,
                sample_rate=16000,
                feature_dim=128,
                decoding_method="greedy_search",
                model_type="nemo_transducer",
            )

        self.provider_used = resolve_parakeet_provider(self.config.provider)
        self._rec = build(self.provider_used)
        if self.provider_used == "cuda":
            # A GPU pode existir sem kernels compatíveis (ex.: Pascal com build CUDA 12): testa 1 s antes de confiar.
            try:
                self._decode_span(self._rec, np.zeros(16000, dtype=np.float32), 16000, 0.0, 1.0)
            except Exception as err:
                if (self.config.provider or "auto").lower() == "cuda":
                    raise TranscriptionError(f"Parakeet em CUDA falhou no teste: {err}") from err
                print(f"[PARAKEET-V3] CUDA falhou no teste ({str(err)[:120]}); usando CPU.", file=sys.stderr, flush=True)
                self.provider_used = "cpu"
                self._rec = build("cpu")
        print(f"[PARAKEET-V3] provider={self.provider_used}", file=sys.stderr, flush=True)
        return self._rec

    @classmethod
    def _build_words(cls, tokens: list[str], instants: list[float]) -> list[dict[str, Any]]:
        words: list[dict[str, Any]] = []
        for tok, inst in zip(tokens, instants):
            if tok.startswith(" ") or not words:
                words.append({"text": tok.strip(), "start": float(inst), "last": float(inst)})
            else:
                words[-1]["text"] += tok
                words[-1]["last"] = float(inst)
        for cur, nxt in zip(words, words[1:]):
            cur["end"] = min(nxt["start"], cur["last"] + cls.FRAME_S)
        if words:
            words[-1]["end"] = words[-1]["last"] + cls.FRAME_S
        return [
            {"text": w["text"], "start": round(w["start"], 4), "end": round(w["end"], 4)}
            for w in words if w["text"].strip()
        ]

    @staticmethod
    def _voiced_gaps(words: list[dict[str, Any]], pcm: np.ndarray, sr: int) -> list[tuple[float, float]]:
        thresh = 10 ** (-32.0 / 20.0)
        step = max(1, int(sr * 0.02))
        out: list[tuple[float, float]] = []
        for prev, nxt in zip(words, words[1:]):
            a, b = prev["end"], nxt["start"]
            if not (0.35 <= b - a <= 3.0):
                continue
            chunk = pcm[int(a * sr) : int(b * sr)]
            n = chunk.size // step
            if n < 1:
                continue
            rms = np.sqrt((chunk[: n * step].reshape(n, step).astype(np.float64) ** 2).mean(axis=1))
            if float((rms > thresh).sum()) * 0.02 >= 0.30:
                out.append((a, b))
        return out

    def _decode_span(self, rec: Any, pcm: np.ndarray, sr: int, a: float, b: float) -> tuple[list[str], list[float]]:
        stream = rec.create_stream()
        stream.accept_waveform(sr, pcm[int(a * sr) : int(b * sr)])
        rec.decode_stream(stream)
        return list(stream.result.tokens), [float(t) + a for t in stream.result.timestamps]

    def transcribe(
        self,
        audio_path: Path | str,
        mapping: AudioTimelineMapping | None = None,
    ) -> TranscriptionResult:
        audio_file = Path(audio_path).resolve()
        if not audio_file.is_file():
            raise TranscriptionError(f"Arquivo de áudio não encontrado: {audio_file}")

        rec = self._ensure_recognizer()
        pcm, sr = _load_pcm_16k_mono(audio_file)
        duration = len(pcm) / sr
        gain_db = _analysis_gain_db(pcm, sr)
        if gain_db > 0:
            pcm = pcm * float(10 ** (gain_db / 20.0))

        tokens: list[str] = []
        instants: list[float] = []
        chunk_list = _silence_split_pieces(
            audio_file, duration, gain_db,
            target_s=self.config.chunk_target_s, ceiling_s=self.config.chunk_ceiling_s,
        )
        for ci, (a, b) in enumerate(chunk_list):
            if ci % 5 == 0:
                print(
                    f"[PARAKEET-V3] Peça {ci + 1}/{len(chunk_list)} ({a:.1f}s -> {b:.1f}s)",
                    file=sys.stderr, flush=True,
                )
            tk, ins = self._decode_span(rec, pcm, sr, a, b)
            tokens.extend(tk)
            instants.extend(ins)

        for prev_t, nxt_t in zip(instants, instants[1:]):
            if nxt_t < prev_t - self.FRAME_S:
                raise TranscriptionError(f"Timestamp inconsistente no Parakeet ({prev_t:.2f}s -> {nxt_t:.2f}s)")

        words = self._build_words(tokens, instants)
        if self.config.second_listen:
            for ga, gb in self._voiced_gaps(words, pcm, sr):
                tk, ins = self._decode_span(rec, pcm, sr, max(0.0, ga - 0.15), min(duration, gb + 0.15))
                rec_words = _drop_noise(self._build_words(tk, ins), _GAP_NOISE)
                inside = [w for w in rec_words if ga < (w["start"] + w["end"]) / 2.0 < gb]
                if inside:
                    words = sorted(words + inside, key=lambda x: (x["start"], x["end"]))

        words = _drop_noise(words)
        offset = mapping.time_offset_seconds if mapping else 0.0
        segments: list[SegmentTimestamp] = []
        run: list[dict[str, Any]] = []
        for idx_w, w in enumerate(words):
            run.append(w)
            is_last = idx_w == len(words) - 1
            paused = not is_last and (words[idx_w + 1]["start"] - w["end"]) >= 0.6
            if w["text"].endswith((".", "!", "?")) or paused or is_last:
                seg_s = round(run[0]["start"], 4)
                seg_e = round(run[-1]["end"], 4)
                w_objs = [
                    WordTimestamp(
                        word=f" {rw['text']}" if wi > 0 else rw["text"],
                        start=rw["start"],
                        end=rw["end"],
                        probability=1.0,
                        source_start=round(rw["start"] + offset, 4),
                        source_end=round(rw["end"] + offset, 4),
                    )
                    for wi, rw in enumerate(run)
                ]
                segments.append(
                    SegmentTimestamp(
                        id=len(segments),
                        start=seg_s,
                        end=seg_e,
                        source_start=round(seg_s + offset, 4),
                        source_end=round(seg_e + offset, 4),
                        text=" ".join(rw["text"] for rw in run),
                        avg_logprob=0.0,
                        no_speech_prob=0.0,
                        words=w_objs,
                    )
                )
                run = []

        versions = get_runtime_tool_versions()
        versions["asr_backend"] = "parakeet-tdt-0.6b-v3-int8"
        versions["asr_provider"] = getattr(self, "provider_used", "custom")
        return TranscriptionResult(
            language=self.config.language or "pt",
            language_probability=1.0,
            duration_seconds=round(duration, 4),
            segments=segments,
            words_count=len(words),
            tool_versions=versions,
            timeline_mapping=mapping.to_dict() if mapping else {"time_offset_seconds": 0.0},
        )


def create_transcriber(
    backend: str = "auto",
    *,
    whisper_config: WhisperConfig | None = None,
    parakeet_config: ParakeetConfig | None = None,
) -> WhisperTranscriber | ParakeetTranscriber:
    """Seleciona Parakeet v3 Ultra (ONNX) quando disponível ou faster-whisper."""
    mode = (backend or "auto").lower()
    if mode == "parakeet":
        return ParakeetTranscriber(parakeet_config)
    if mode == "whisper":
        return WhisperTranscriber(whisper_config)
    if is_parakeet_available(parakeet_config.model_dir if parakeet_config else None):
        return ParakeetTranscriber(parakeet_config)
    return WhisperTranscriber(whisper_config)


def build_hierarchical_overview(
    transcription: TranscriptionResult,
    window_duration_seconds: float = 600.0,
    overlap_duration_seconds: float = 60.0,
) -> list[dict[str, Any]]:
    """Organiza a transcrição em blocos macro com sobreposição para consumo estruturado da LLM.

    Permite que o orquestrador analise gravações longas (1h a 3h) em janelas sem truncar
    frases nas bordas e sem inventar candidatos por regras mecânicas.
    """
    if not transcription.segments:
        return []

    blocks: list[dict[str, Any]] = []
    total_duration = transcription.duration_seconds
    block_start = 0.0
    block_id = 0

    while block_start < total_duration:
        block_end = min(block_start + window_duration_seconds, total_duration)

        # Selecionar segmentos contidos ou sobrepostos na janela
        matching_segments = [
            s
            for s in transcription.segments
            if (s.source_start < block_end and s.source_end > block_start)
        ]

        text_content = " ".join(s.text for s in matching_segments)
        word_count = sum(len(s.words) for s in matching_segments)

        blocks.append(
            {
                "block_id": block_id,
                "start_seconds": round(block_start, 2),
                "end_seconds": round(block_end, 2),
                "segments_count": len(matching_segments),
                "approximate_words": word_count,
                "text_summary_preview": text_content[:300] + ("..." if len(text_content) > 300 else ""),
            }
        )

        block_id += 1
        # Avançar respeitando a sobreposição
        block_start += window_duration_seconds - overlap_duration_seconds

    return blocks
