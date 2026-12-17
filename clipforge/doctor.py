"""Verifica se esta máquina está pronta para o ClipForge: verde/vermelho por item, com a ação para cada falha.

    clipforge doctor            # (ou python -m clipforge.doctor)
    clipforge doctor --json
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WIN = os.name == "nt"
MAC = sys.platform == "darwin"


def _run(cmd: list[str]) -> tuple[bool, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30, shell=False)
        return r.returncode == 0, (r.stdout or r.stderr).strip().splitlines()[0] if (r.stdout or r.stderr) else ""
    except Exception as err:
        return False, str(err)


def _install_hint(pkg: str) -> str:
    if WIN:
        return {"ffmpeg": "winget install Gyan.FFmpeg", "node": "winget install OpenJS.NodeJS.LTS"}[pkg]
    if MAC:
        return {"ffmpeg": "brew install ffmpeg", "node": "brew install node"}[pkg]
    return {"ffmpeg": "sudo apt install ffmpeg", "node": "instale Node 18+ (https://nodejs.org)"}[pkg]


def checks() -> list[dict]:
    out: list[dict] = []

    def add(name: str, ok: bool, detail: str = "", fix: str = "", optional: bool = False) -> None:
        out.append({"item": name, "ok": ok, "detail": detail, "fix": "" if ok else fix, "optional": optional})

    add("Python 3.11+", sys.version_info >= (3, 11), platform.python_version(), "Instale Python 3.11 ou 3.12.")
    venv_ok = sys.prefix != sys.base_prefix or (ROOT / ".venv").exists()
    add("venv do ClipForge", venv_ok, sys.prefix, "python install.py")
    for mod, label in (("jsonschema", "jsonschema"), ("av", "PyAV"), ("numpy", "numpy"), ("onnxruntime", "onnxruntime"),
                       ("sherpa_onnx", "sherpa-onnx (Parakeet)"), ("yaml", "PyYAML"), ("yt_dlp", "yt-dlp (vídeo por URL)"),
                       ("scipy", "scipy (sons)"), ("soundfile", "soundfile (sons)"), ("requests", "requests (busca de B-roll)")):
        try:
            importlib.import_module(mod)
            add(f"Python: {label}", True)
        except Exception as err:
            add(f"Python: {label}", False, str(err)[:80], "python install.py (refaz o pip install -r requirements.lock)")
    ok, ver = _run(["ffmpeg", "-hide_banner", "-version"]) if shutil.which("ffmpeg") else (False, "não encontrado")
    add("ffmpeg/ffprobe", ok and bool(shutil.which("ffprobe")), ver[:60], _install_hint("ffmpeg"))
    node = shutil.which("node")
    ok, ver = _run([node, "--version"]) if node else (False, "não encontrado")
    major = int(ver.lstrip("v").split(".")[0]) if ok and ver.startswith("v") else 0
    add("Node 18+", major >= 18, ver, _install_hint("node"))
    nm = ROOT / "node_modules" / "@remotion" / "cli"
    add("Remotion (node_modules)", nm.is_dir(), "", "npm ci   (na pasta do ClipForge)")
    browser = list((ROOT / "node_modules" / ".remotion").rglob("chrome-headless-shell*")) if nm.is_dir() else []
    add("Chromium do Remotion", bool(browser), "", "npx remotion browser ensure")
    panel = ROOT / "assets" / "panel" / "index.html"
    add("Painel (build)", panel.is_file(), "", "npm run panel:build")
    from .setup_models import PARAKEET_DIR, PARAKEET_FILES, RVM_PATH, YOLO_PATH
    add("Modelo de transcrição (Parakeet)", all((ROOT / PARAKEET_DIR / f).is_file() for f in PARAKEET_FILES), "",
        "clipforge setup-models")
    try:  # carrega e roda o detector de verdade: sem ele o enquadramento automático desliga (câmera no centro)
        import numpy as np

        from .framing import MODEL
        from .tracking import detect_persons_in_frame

        detect_persons_in_frame(np.zeros((360, 640, 3), dtype=np.uint8), model_path=MODEL)
        add("Enquadramento automático (detector YOLOv5n)", True, str(MODEL.relative_to(ROOT)))
    except Exception as err:
        add("Enquadramento automático (detector YOLOv5n)", False, str(err)[:80],
            "clipforge setup-models (ou git pull: o modelo vem em vendor/models)")
    from . import diarize

    add("Separação de vozes (active speaker pela voz)", diarize.available(),
        "sem ela o active speaker segue só pela boca", "clipforge setup-models (baixa 35 MB)", optional=True)
    add("Modelo de recorte (RVM)", (ROOT / RVM_PATH).is_file(), "só para 'atrás da pessoa'", "clipforge setup-models",
        optional=True)
    fonts = ROOT / "public" / "fonts"
    add("Fontes livres (Poppins, Inter, Lora, Playfair)", (fonts / "poppins").is_dir() and (fonts / "inter").is_dir(),
        "", "git pull (vêm no repositório)")
    from . import fonts as fontlib

    absent = fontlib.local_missing()
    covered = all((fonts / fontlib.SUBST / rel).is_file() for rel in absent)
    add("Fonte Widescreen Ex (comercial, opcional)", not absent,
        "presente" if not absent else ("usando a substituta do Google (Unbounded) até você copiar a original"
                                       if covered else "sem a original e sem substituta"),
        f"opcional: copie Widescreen-Ex-SemiBold.ttf para {fonts} e Widescreen-Ex-Black.ttf para {fonts / 'ivpcast'}"
        + ("" if covered else "; ou rode com internet: clipforge fonts verificar"), optional=True)
    try:
        from .hardware import calibrated_concurrency, summary
        add("Perfil de hardware", True, summary(ROOT))
        add("Calibração do render", calibrated_concurrency(ROOT) is not None,
            "mede quantas instâncias do Remotion rendem mais", "roda sozinha no 1º render (uma vez por máquina)",
            optional=True)
    except Exception as err:
        add("Perfil de hardware", False, str(err)[:80], "python install.py")
    skill = Path.home() / ".claude" / "skills" / "clipforge" / "SKILL.md"
    add("Skill instalada (Claude Code)", skill.is_file(), str(skill), "python install.py --skill-only", optional=True)
    if WIN:
        cursor_bases = [Path.home() / "AppData" / "Local" / "Cursor" / "AgentStores" / "cursor_agent_stores"]
    elif MAC:
        cursor_bases = [Path.home() / "Library" / "Application Support" / "Cursor" / "AgentStores" / "cursor_agent_stores"]
    else:
        cursor_bases = [Path.home() / ".config" / "Cursor" / "AgentStores" / "cursor_agent_stores"]
    cursor_skill = None
    for base in cursor_bases:
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            candidate = child / "files" / "skills" / "clipforge" / "SKILL.md"
            if child.is_dir() and child.name.startswith("u") and candidate.is_file():
                cursor_skill = candidate
                break
    add("Skill instalada (Cursor)", cursor_skill is not None, str(cursor_skill or ""),
        "python install.py --skill-only", optional=True)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="clipforge doctor")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    res = checks()
    bad = [r for r in res if not r["ok"] and not r["optional"]]
    if args.json:
        print(json.dumps({"ok": not bad, "checks": res}, ensure_ascii=False, indent=1))
        return 0 if not bad else 1
    for r in res:
        mark = "OK " if r["ok"] else ("-- " if r["optional"] else "XX ")
        line = f"[{mark}] {r['item']}"
        if r["detail"]:
            line += f"  ({r['detail']})"
        print(line)
        if not r["ok"]:
            print(f"       -> {r['fix']}")
    print()
    print("Tudo pronto." if not bad else f"{len(bad)} item(ns) obrigatório(s) faltando. Rode as ações indicadas (->).")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
