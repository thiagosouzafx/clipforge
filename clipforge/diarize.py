"""Quem fala quando, pela voz (diarização local, sem internet na hora de rodar).

Usa o sherpa-onnx, que já é dependência do ClipForge (transcrição), com dois modelos pequenos baixados pelo
`setup-models`: segmentação pyannote 3.0 (MIT, 1,5 MB em int8) e o extrator de voz CAM++ do 3D-Speaker
(Apache-2.0, 28 MB). Roda na CPU em ~1/8 do tempo do áudio.

O enquadramento usa isto no plano aberto: a voz diz QUANDO a vez muda (inclusive uma pergunta curta do host),
e o movimento da boca diz DE QUEM é cada voz. Sem os modelos, ou se algo falhar, devolve None e o enquadramento
segue só pela boca, como antes.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SEG_MODEL = ROOT / "models" / "diarizacao" / "segmentation.int8.onnx"
EMB_MODEL = ROOT / "models" / "diarizacao" / "campplus.onnx"
SEG_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/"
           "sherpa-onnx-pyannote-segmentation-3-0.tar.bz2")
EMB_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
           "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx")
THRESHOLD = 0.5      # distância de corte entre vozes (menor = separa mais)
_ENGINE: Any = None
_ENGINE_ERR: str | None = None


def available() -> bool:
    if os.environ.get("CLIPFORGE_DIARIZACAO", "1") == "0":
        return False
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        return False
    return SEG_MODEL.is_file() and EMB_MODEL.is_file()


def _engine() -> Any:
    global _ENGINE, _ENGINE_ERR
    if _ENGINE is not None or _ENGINE_ERR is not None:
        return _ENGINE
    try:
        import sherpa_onnx

        threads = max(1, min(4, (os.cpu_count() or 2) // 2))
        cfg = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(SEG_MODEL)),
                num_threads=threads),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(EMB_MODEL), num_threads=threads),
            clustering=sherpa_onnx.FastClusteringConfig(num_clusters=-1, threshold=THRESHOLD),
            min_duration_on=0.2, min_duration_off=0.3)
        if not cfg.validate():
            raise ValueError("configuração da diarização inválida")
        _ENGINE = sherpa_onnx.OfflineSpeakerDiarization(cfg)
    except Exception as err:  # noqa: BLE001 - qualquer falha aqui só desliga a diarização
        _ENGINE_ERR = str(err)
        print(f"[diarização] indisponível: {err}", file=sys.stderr)
    return _ENGINE


def _audio(video: Path, a: float, b: float, rate: int) -> np.ndarray | None:
    import av

    chunks: list[np.ndarray] = []
    first: float | None = None
    with av.open(str(video)) as c:
        if not c.streams.audio:
            return None
        s = c.streams.audio[0]
        tb = float(s.time_base)
        res = av.AudioResampler(format="flt", layout="mono", rate=rate)
        c.seek(int(max(0.0, a - 0.5) / tb), stream=s)
        for f in c.decode(s):
            if f.pts is None:
                continue
            t = float(f.pts * tb)
            if t > b:
                break
            for r in res.resample(f):
                if first is None:
                    first = t
                chunks.append(r.to_ndarray().reshape(-1))
    if not chunks or first is None:
        return None
    sig = np.concatenate(chunks).astype(np.float32)
    i0 = max(0, int((a - first) * rate))
    return sig[i0:i0 + int((b - a) * rate)]


def turns(video: Path | str, a: float, b: float) -> list[tuple[float, float, int]] | None:
    """[(início, fim, voz)] no tempo do arquivo, entre a e b. None se a diarização não estiver disponível."""
    if not available() or b - a < 2.0:
        return None
    sd = _engine()
    if sd is None:
        return None
    try:
        sig = _audio(Path(video), a, b, sd.sample_rate)
        if sig is None or len(sig) < sd.sample_rate:
            return None
        out = sd.process(sig).sort_by_start_time()
        return [(round(a + r.start, 3), round(a + r.end, 3), int(r.speaker)) for r in out]
    except Exception as err:  # noqa: BLE001
        print(f"[diarização] falhou neste trecho: {err}", file=sys.stderr)
        return None


def download(log=print) -> bool:
    """Baixa os dois modelos (idempotente). Devolve True se ficaram no lugar."""
    import shutil
    import tarfile
    import tempfile
    import urllib.request

    SEG_MODEL.parent.mkdir(parents=True, exist_ok=True)
    if not EMB_MODEL.is_file():
        log("Baixando modelo de voz (diarização, 28 MB) ...")
        tmp = EMB_MODEL.with_suffix(".part")
        with urllib.request.urlopen(EMB_URL) as r, tmp.open("wb") as f:
            shutil.copyfileobj(r, f, length=1 << 20)
        tmp.replace(EMB_MODEL)
    if not SEG_MODEL.is_file():
        log("Baixando modelo de segmentação de fala (diarização, 7 MB) ...")
        with tempfile.TemporaryDirectory() as td:
            arc = Path(td) / "seg.tar.bz2"
            with urllib.request.urlopen(SEG_URL) as r, arc.open("wb") as f:
                shutil.copyfileobj(r, f, length=1 << 20)
            with tarfile.open(arc) as tar:
                member = next(m for m in tar.getmembers() if m.name.endswith("model.int8.onnx"))
                src = tar.extractfile(member)
                assert src is not None
                with SEG_MODEL.open("wb") as f:
                    shutil.copyfileobj(src, f)
    return SEG_MODEL.is_file() and EMB_MODEL.is_file()
