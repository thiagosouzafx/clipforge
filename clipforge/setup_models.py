"""Baixa os modelos locais que o ClipForge usa (idempotente).

    python -m clipforge.setup_models            # Parakeet v3 INT8 (transcrição) + RVM (recorte)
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
    if not args.check:
        if not parakeet_ok():
            get_parakeet()
        if not YOLO_PATH.is_file() and YOLO_VENDOR.is_file():
            YOLO_PATH.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(YOLO_VENDOR, YOLO_PATH)
        if not RVM_PATH.is_file():
            download(RVM_URL, RVM_PATH)
    try:
        import sherpa_onnx  # noqa: F401
        sherpa = True
    except ImportError:
        sherpa = False
    status = {"parakeet_model": parakeet_ok(), "sherpa_onnx": sherpa, "rvm": RVM_PATH.is_file()}
    print(json.dumps(status))
    return 0 if all(status.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
