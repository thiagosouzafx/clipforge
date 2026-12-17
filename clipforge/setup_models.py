"""Baixa os modelos locais que o ClipForge usa (idempotente).

    python -m clipforge.setup_models            # Parakeet v3 INT8 (transcrição) + RVM (recorte) + diarização
    python -m clipforge.setup_models --check    # só verifica
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

PARAKEET_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2"
PARAKEET_DIR = Path("models/parakeet-tdt-0.6b-v3-int8")
PARAKEET_FILES = ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")
RVM_URL = "https://github.com/PeterL1n/RobustVideoMatting/releases/download/v1.0.0/rvm_mobilenetv3_fp32.onnx"
RVM_PATH = Path("weights/rvm_mobilenetv3_fp32.onnx")
# Detector do tracking: pequeno (4 MB), vem no repositório em vendor/ e é copiado para models/.
YOLO_PATH = Path("models/tracking/yolov5n.onnx")
YOLO_VENDOR = Path("vendor/models/yolov5n.onnx")
ROOT = Path(__file__).resolve().parent.parent


def parakeet_ok() -> bool:
    return all((PARAKEET_DIR / f).is_file() for f in PARAKEET_FILES)


def download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"Baixando {url.rsplit('/', 1)[-1]} ...", file=sys.stderr)
    with urllib.request.urlopen(url) as r, dest.open("wb") as f:
        shutil.copyfileobj(r, f, length=1 << 20)


def get_parakeet() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "parakeet.tar.bz2"
        download(PARAKEET_URL, archive)
        with tarfile.open(archive) as tar:
            tar.extractall(tmp)
        src = next(p.parent for p in Path(tmp).rglob("encoder.int8.onnx"))
        PARAKEET_DIR.mkdir(parents=True, exist_ok=True)
        for f in PARAKEET_FILES:
            shutil.copy2(src / f, PARAKEET_DIR / f)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--check", action="store_true")
    args = p.parse_args(argv)
    os.chdir(ROOT)  # caminhos relativos à raiz do ClipForge, de qualquer pasta
    from . import diarize

    failed: list[str] = []
    if not args.check:
        # O detector do enquadramento primeiro e sem internet (vem no repositório): uma falha de download nos
        # outros modelos não pode deixar o enquadramento desligado, como acontecia antes.
        if not YOLO_PATH.is_file() and YOLO_VENDOR.is_file():
            YOLO_PATH.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(YOLO_VENDOR, YOLO_PATH)
        for name, ok, get in (("parakeet", parakeet_ok, get_parakeet),
                              ("rvm", RVM_PATH.is_file, lambda: download(RVM_URL, RVM_PATH)),
                              ("diarizacao", diarize.available, lambda: diarize.download(
                                  lambda m: print(m, file=sys.stderr)))):
            if ok():
                continue
            try:
                get()
            except Exception as err:  # noqa: BLE001 - segue com os outros; o doctor mostra o que faltou
                failed.append(name)
                print(f"Falhou ao baixar {name}: {err}", file=sys.stderr)
    try:
        import sherpa_onnx  # noqa: F401
        sherpa = True
    except ImportError:
        sherpa = False
    status = {"parakeet_model": parakeet_ok(), "sherpa_onnx": sherpa, "rvm": RVM_PATH.is_file(),
              "tracking": YOLO_PATH.is_file() or YOLO_VENDOR.is_file(),
              "diarizacao": diarize.available()}
    print(json.dumps(status))
    # A diarização é opcional (sem ela o enquadramento segue pela boca): não reprova a instalação.
    return 0 if all(v for k, v in status.items() if k != "diarizacao") else 1


if __name__ == "__main__":
    sys.exit(main())
