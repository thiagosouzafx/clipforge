#!/usr/bin/env python3
"""Instalador do ClipForge (só biblioteca padrão; idempotente; pode rodar de novo a qualquer momento).

    python install.py                  # instala/atualiza tudo e instala a skill nos harnesses encontrados
    python install.py --update         # git pull + tudo acima
    python install.py --skill-only     # só (re)copia a skill e o agente curador
    python install.py --jobs-dir D:/clipforge-jobs   # onde os jobs ficam (padrão: <ClipForge>/jobs)
    python install.py --skip-models    # não baixa modelos (ex.: sem internet)

Etapas: 1 requisitos do sistema · 2 venv + pacotes Python · 3 Node + Remotion + Chromium · 4 modelos ·
5 configuração local · 6 skill nos harnesses · 7 doctor. Cada etapa pula sozinha o que já está pronto.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WIN = os.name == "nt"
MAC = sys.platform == "darwin"
VENV_PY = ROOT / ".venv" / ("Scripts/python.exe" if WIN else "bin/python")
LAUNCHER = ROOT / ("clipforge.cmd" if WIN else "clipforge.sh")
SKILL_SRC = ROOT / "skill" / "clipforge"


def step(n: int, title: str) -> None:
    print(f"\n[{n}/7] {title}", flush=True)


def ok(msg: str) -> None:
    print(f"   OK  {msg}", flush=True)


def fail(msg: str, fix: str) -> None:
    print(f"   XX  {msg}\n       -> {fix}", flush=True)


def run(cmd: list[str], **kw) -> int:
    print("   $ " + " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run([str(c) for c in cmd], cwd=kw.pop("cwd", ROOT), **kw).returncode


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def hint(pkg: str) -> str:
    table = {
        "ffmpeg": ("winget install Gyan.FFmpeg", "brew install ffmpeg", "sudo apt install ffmpeg"),
        "node": ("winget install OpenJS.NodeJS.LTS", "brew install node", "instale Node 20 LTS de https://nodejs.org"),
        "git": ("winget install Git.Git", "xcode-select --install", "sudo apt install git"),
    }[pkg]
    return table[0] if WIN else table[1] if MAC else table[2]


def system_requirements() -> bool:
    step(1, "Requisitos do sistema")
    good = True
    if sys.version_info < (3, 11):
        fail(f"Python {platform.python_version()}", "instale Python 3.12 (python.org) e rode de novo com ele")
        good = False
    else:
        ok(f"Python {platform.python_version()}")
    for exe, pkg in (("ffmpeg", "ffmpeg"), ("ffprobe", "ffmpeg"), ("node", "node"), ("npm", "node")):
        if shutil.which(exe):
            ok(exe)
        else:
            fail(f"{exe} não encontrado", f"{hint(pkg)}  (depois abra um terminal novo)")
            good = False
    node = shutil.which("node")
    if node:
        v = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip()
        if int(v.lstrip("v").split(".")[0] or 0) < 18:
            fail(f"Node {v}", hint("node"))
            good = False
    return good


def _is_link(p: Path) -> bool:
    return p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())


def _unlink(p: Path) -> None:
    p.unlink() if p.is_symlink() else os.rmdir(p)  # junction: rmdir remove só o atalho, não o destino


def _drop_broken_links() -> None:
    """.venv/models/weights podem ser atalhos para uma instalação antiga que sumiu: remove só o atalho.
    Uma .venv sem pyvenv.cfg (incompleta) é renomeada e recriada."""
    for name in (".venv", "models", "weights"):
        p = ROOT / name
        if _is_link(p) and (not p.exists() or (name == ".venv" and not (p / "pyvenv.cfg").is_file())):
            _unlink(p)
            print(f"   (atalho quebrado removido: {p})")
    venv = ROOT / ".venv"
    if venv.exists() and not (venv / "pyvenv.cfg").is_file():
        import time
        bad = ROOT / f".venv.incompleta-{time.strftime('%Y%m%d-%H%M%S')}"
        venv.rename(bad)
        print(f"   (.venv incompleta renomeada para {bad.name}; pode apagar)")


def python_env() -> bool:
    step(2, "Ambiente Python (.venv + requirements.lock)")
    _drop_broken_links()
    if not VENV_PY.exists():
        if run([sys.executable, "-m", "venv", ROOT / ".venv"]):
            fail("não consegui criar a .venv", "confira a instalação do Python")
            return False
    stamp = ROOT / ".venv" / ".clipforge-lock"
    lock = ROOT / "requirements.lock"
    if stamp.is_file() and stamp.read_text() == sha(lock):
        ok("pacotes já instalados")
        return True
    if run([VENV_PY, "-m", "pip", "install", "-r", lock]):
        fail("pip install falhou", "leia o erro acima; sem internet, rode de novo quando houver conexão")
        return False
    stamp.write_text(sha(lock))
    ok("pacotes instalados")
    return True


def node_env() -> bool:
    step(3, "Node + Remotion + Chromium + painel")
    npm, npx = shutil.which("npm"), shutil.which("npx")
    stamp = ROOT / "node_modules" / ".clipforge-lock"
    lock = ROOT / "package-lock.json"
    ready = (ROOT / "node_modules" / "@remotion" / "cli").is_dir()
    if not ready or (stamp.is_file() and stamp.read_text() != sha(lock)):
        # instalação nova: npm ci; atualização: npm install (preserva o Chromium já baixado em node_modules/.remotion)
        cmd = [npm, "install" if ready else "ci", "--no-audit", "--no-fund"]
        if run(cmd):
            fail("npm falhou", "leia o erro acima (internet? permissão na pasta?)")
            return False
    stamp.write_text(sha(lock))
    ok("node_modules")
    if not list((ROOT / "node_modules" / ".remotion").rglob("chrome-headless-shell*")):
        if run([npx, "remotion", "browser", "ensure"]):
            fail("Chromium do Remotion não instalou", "npx remotion browser ensure  (na pasta do ClipForge)")
            return False
    ok("Chromium do Remotion")
    if not (ROOT / "assets" / "panel" / "index.html").is_file():
        run([npm, "run", "panel:build"])
    ok("painel")
    return True


def models(skip: bool) -> bool:
    step(4, "Modelos locais (transcrição, tracking, recorte)")
    if skip:
        ok("pulado (--skip-models)")
        return True
    if run([VENV_PY, "-m", "clipforge.setup_models"]):
        fail("download dos modelos falhou", "rode de novo com internet: clipforge setup-models")
        return False
    ok("modelos prontos")
    # Fontes do Google que os presets usam e substituta das comerciais que faltam (Widescreen Ex → Unbounded).
    run([VENV_PY, "-m", "clipforge.fonts", "verificar"])
    return True


def local_config(jobs_dir: str | None) -> None:
    step(5, "Configuração local (clipforge.local.json)")
    f = ROOT / "clipforge.local.json"
    cfg = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    if jobs_dir:
        cfg["jobs_dir"] = str(Path(jobs_dir).expanduser().resolve())
    cfg.setdefault("jobs_dir", str(ROOT / "jobs"))
    Path(cfg["jobs_dir"]).mkdir(parents=True, exist_ok=True)
    cfg["home"] = str(ROOT)
    cfg["launcher"] = str(LAUNCHER)
    f.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not WIN:
        LAUNCHER.chmod(0o755)
    ok(f"jobs em {cfg['jobs_dir']}")
    ok(f"launcher: {LAUNCHER}")


def _render_skill(dst: Path) -> None:
    """Copia a skill trocando {{CLIPFORGE}} pelo launcher absoluto desta máquina (cópia, não symlink)."""
    if dst.exists():
        if (dst / ".clipforge-installed").is_file():
            shutil.rmtree(dst)
        else:  # skill antiga copiada à mão: guarda fora da pasta de skills (senão o harness carrega duas)
            import time
            bak = Path.home() / ".clipforge" / "backups" / f"{dst.parent.parent.name}-skill-{time.strftime('%Y%m%d-%H%M%S')}"
            bak.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dst), str(bak))
            print(f"   (skill antiga guardada em {bak})")
    shutil.copytree(SKILL_SRC, dst, ignore=shutil.ignore_patterns("agents"))
    (dst / ".clipforge-installed").write_text(str(ROOT), encoding="utf-8")
    cf = LAUNCHER.as_posix()
    cf_q = f'"{cf}"' if " " in cf else cf
    for p in dst.rglob("*.md"):
        text = p.read_text(encoding="utf-8")
        cfg_file = ROOT / "clipforge.local.json"
        jobs = json.loads(cfg_file.read_text(encoding="utf-8")).get("jobs_dir") if cfg_file.is_file() else None
        jobs = Path(jobs or ROOT / "jobs").as_posix()
        new = (text.replace("{{CLIPFORGE}}", cf_q).replace("{{CLIPFORGE_HOME}}", ROOT.as_posix())
               .replace("{{JOBS_DIR}}", jobs))
        if new != text:
            p.write_text(new, encoding="utf-8")


def _cursor_user_skill_dirs(home: Path) -> list[Path]:
    """Skills pessoais do Cursor ficam em skills/<nome>/ no user Agent Store (pasta u…)."""
    if WIN:
        bases = [home / "AppData" / "Local" / "Cursor" / "AgentStores" / "cursor_agent_stores"]
    else:
        bases = [
            home / ".config" / "Cursor" / "AgentStores" / "cursor_agent_stores",
            home / "Library" / "Application Support" / "Cursor" / "AgentStores" / "cursor_agent_stores",
        ]
    found = []
    for base in bases:
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            if child.is_dir() and child.name.startswith("u") and (child / "files").is_dir():
                found.append(child / "files" / "skills" / "clipforge")
    return found


def _install_agent(src: Path, dst: Path, label: str, **front: str | None) -> None:
    """Copia o subagente trocando campos do cabeçalho (None remove): cada IDE aceita valores diferentes em `model`."""
    lines = src.read_text(encoding="utf-8").splitlines()
    end = lines.index("---", 1)
    head = []
    for line in lines[:end]:
        key = line.partition(":")[0]
        value = front.get(key, line)
        if value is not None:
            head.append(line if value is line else f"{key}: {value}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n".join(head + lines[end:]) + "\n", encoding="utf-8")
    ok(f"subagente curador ({label}): {dst}")


def install_skill() -> list[str]:
    step(6, "Skill nos harnesses")
    home = Path.home()
    targets = []
    # Claude Code (instala sempre: é o harness principal)
    targets.append(("Claude Code", home / ".claude" / "skills" / "clipforge"))
    if (home / ".codex").is_dir():
        # Codex atual lê ~/.agents/skills; versões antigas, ~/.codex/skills (mesma cópia nas duas)
        targets.append(("Codex", home / ".agents" / "skills" / "clipforge"))
        targets.append(("Codex (legado)", home / ".codex" / "skills" / "clipforge"))
    if (home / ".gemini").is_dir():
        targets.append(("Antigravity", home / ".gemini" / "config" / "skills" / "clipforge"))
        if (home / ".gemini" / "antigravity" / "skills").is_dir():
            targets.append(("Antigravity (legado)", home / ".gemini" / "antigravity" / "skills" / "clipforge"))
    for dst in _cursor_user_skill_dirs(home):
        targets.append(("Cursor", dst))
    done = []
    for name, dst in targets:
        dst.parent.mkdir(parents=True, exist_ok=True)
        _render_skill(dst)
        ok(f"{name}: {dst}")
        done.append(str(dst))
    agent = SKILL_SRC / "agents" / "clipforge-curator.md"
    if agent.is_file():
        _install_agent(agent, home / ".claude" / "agents" / "clipforge-curator.md", "Claude Code")
        # Cursor: `model` é inherit ou um id do Cursor ("sonnet" é apelido do Claude Code); quem dispara pode trocar.
        _install_agent(agent, home / ".cursor" / "agents" / "clipforge-curator.md", "Cursor", model="inherit", tools=None)
        if (home / ".gemini").is_dir():
            # Antigravity: `model` é flash ou pro e não dá para trocar ao disparar; por isso são dois agentes.
            base = home / ".gemini" / "config" / "agents"
            _install_agent(agent, base / "clipforge-curator.md", "Antigravity", model="flash", tools=None)
            _install_agent(agent, base / "clipforge-curator-forte.md", "Antigravity, forte",
                           name="clipforge-curator-forte", model="pro", tools=None)
    toml = SKILL_SRC / "agents" / "clipforge-curator.toml"
    if toml.is_file() and (home / ".codex").is_dir():
        tdst = home / ".codex" / "agents" / "clipforge-curator.toml"
        tdst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(toml, tdst)
        ok(f"subagente curador (Codex): {tdst}")
    if not _cursor_user_skill_dirs(home):
        print(f"   Cursor: user Agent Store não encontrado. Aponte para {SKILL_SRC / 'SKILL.md'} "
              f"(troque o marcador CLIPFORGE entre chaves duplas por {LAUNCHER.as_posix()}).")
    return done


def doctor() -> bool:
    step(7, "Verificação (clipforge doctor)")
    return run([VENV_PY, "-m", "clipforge.doctor"]) == 0


def main() -> int:
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--update", action="store_true", help="git pull antes de instalar")
    ap.add_argument("--skill-only", action="store_true")
    ap.add_argument("--skip-models", action="store_true")
    ap.add_argument("--jobs-dir")
    args = ap.parse_args()
    print(f"ClipForge em {ROOT}")
    if " " in str(ROOT):
        print("   AVISO: a pasta tem espaço no caminho. Funciona, mas agentes erram mais com aspas."
              " Se puder, mova para uma pasta sem espaços (ex.: C:/clipforge) e rode de novo.")
    if args.update:
        if (ROOT / ".git").is_dir() and shutil.which("git"):
            run(["git", "pull", "--ff-only"])
        else:
            print("   (sem git: pulei o pull)")
    if args.skill_only:
        local_config(args.jobs_dir)
        install_skill()
        return 0
    if not system_requirements():
        print("\nInstale o que falta (-> acima), abra um terminal novo e rode de novo: python install.py")
        return 1
    if not python_env() or not node_env() or not models(args.skip_models):
        print("\nUma etapa falhou (veja -> acima). Corrija e rode de novo: python install.py (ele retoma).")
        return 1
    local_config(args.jobs_dir)
    install_skill()
    good = doctor()
    print("\nPronto. Use no harness: \"processe o vídeo <arquivo ou URL> com o clipforge\"." if good else
          "\nInstalado, mas o doctor apontou itens (veja acima).")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
