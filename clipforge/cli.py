"""Ponto de entrada único: `clipforge <comando> [args]` (launchers clipforge.cmd / clipforge na raiz).

Roda sempre com o Python da .venv e com a pasta do ClipForge como diretório de trabalho, de qualquer pasta.
Caminhos relativos que existem na pasta de onde você chamou são convertidos para absolutos antes.

Comandos principais (o resto: `clipforge <modulo>` = `python -m clipforge.<modulo>`):
    next          estado do job e próximo passo (o loop da skill)
    curate        monta o edit-plan.json a partir das saídas dos curadores
    panel         abre o painel de revisão em segundo plano e imprime o link
    doctor        verifica a instalação
    clean         apaga _trabalho/ de um job
    hardware      perfil de hardware do render
    setup-models  baixa/copia os modelos locais
    migrate       move um job antigo para o layout entrega/ + _trabalho/
"""

from __future__ import annotations

import json
import os
import runpy
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALIASES = {
    "setup-models": "setup_models",
    "migrate": "jobpaths",
    "panel-server": "review_panel",
}


def local_config() -> dict:
    f = ROOT / "clipforge.local.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    except Exception:
        return {}


def _absolutize(args: list[str], cwd: Path) -> list[str]:
    out = []
    for a in args:
        if a.startswith("-") or "://" in a:
            out.append(a)
            continue
        p = Path(a)
        out.append(str((cwd / p).resolve()) if not p.is_absolute() and (cwd / p).exists() else a)
    return out


def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def panel(args: list[str]) -> int:
    """Painel em segundo plano (não bloqueia o agente). Reaproveita um painel já aberto na porta."""
    import argparse

    from .jobpaths import work

    ap = argparse.ArgumentParser(prog="clipforge panel")
    ap.add_argument("--job-dir", required=True, type=Path)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--restart", action="store_true", help="encerra o painel atual nesta porta e abre de novo")
    a = ap.parse_args(args)
    job = a.job_dir.resolve()
    if not a.restart:
        # reaproveita um painel deste job; se a porta serve outro job, usa a próxima porta livre
        for port in range(a.port, a.port + 20):
            if not _port_open(port):
                a.port = port
                break
            if _served_job(port) == job.name:
                print(json.dumps({"ok": True, "url": f"http://127.0.0.1:{port}/",
                                  "note": "painel deste job já estava aberto"}, ensure_ascii=False))
                return 0
    url = f"http://127.0.0.1:{a.port}/"  # localhost pode cair no IPv6 (::1) e o painel só escuta no IPv4
    if a.restart and _port_open(a.port):
        _kill_port(a.port)
    logs = work(job, "logs")
    logs.mkdir(parents=True, exist_ok=True)
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000008  # DETACHED_PROCESS
    with (logs / "review_panel.log").open("ab") as out, (logs / "review_panel.err.log").open("ab") as err:
        subprocess.Popen([sys.executable, "-m", "clipforge.review_panel", "--job-dir", str(job), "--port",
                          str(a.port), "--workspace", str(ROOT)], cwd=ROOT, stdout=out, stderr=err,
                         stdin=subprocess.DEVNULL, creationflags=flags, start_new_session=os.name != "nt")
    for _ in range(40):
        if _port_open(a.port):
            print(json.dumps({"ok": True, "url": url}, ensure_ascii=False))
            return 0
        time.sleep(0.5)
    print(json.dumps({"ok": False, "error": f"painel não abriu; veja {logs / 'review_panel.err.log'}"},
                     ensure_ascii=False))
    return 1


def ensure_panel(job: Path, port: int = 8765) -> dict:
    """Painel deste job no ar (abre ou reabre em segundo plano, fora do terminal). Devolve {"ok", "url"} ou o erro."""
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = panel(["--job-dir", str(job), "--port", str(port)])
    try:
        return json.loads(buf.getvalue().strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"ok": code == 0}


def _served_job(port: int) -> str | None:
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/batch", timeout=3) as r:
            return json.loads(r.read().decode("utf-8")).get("job")
    except Exception:
        return None


def _kill_port(port: int) -> None:
    if os.name == "nt":
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout
        pids = {ln.split()[-1] for ln in out.splitlines() if f":{port} " in ln and "LISTENING" in ln}
        for pid in pids:
            subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True)
    else:
        subprocess.run(["sh", "-c", f"lsof -ti tcp:{port} | xargs kill"], capture_output=True)
    time.sleep(1)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    cfg = local_config()
    if cfg.get("jobs_dir"):
        os.environ.setdefault("CLIPFORGE_JOBS_DIR", cfg["jobs_dir"])
    os.environ.setdefault("CLIPFORGE_HOME", str(ROOT))
    cmd, rest = argv[0], _absolutize(argv[1:], Path.cwd())
    os.chdir(ROOT)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    if cmd == "panel":
        return panel(rest)
    module = ALIASES.get(cmd, cmd.replace("-", "_"))
    if cmd == "migrate":
        rest = ["migrate", *rest]
    sys.argv = [f"clipforge {cmd}", *rest]
    try:
        runpy.run_module(f"clipforge.{module}", run_name="__main__", alter_sys=True)
    except SystemExit as exc:
        return int(exc.code or 0) if not isinstance(exc.code, str) else (print(exc.code) or 1)
    except ModuleNotFoundError as exc:
        if exc.name == f"clipforge.{module}":
            print(f"Comando desconhecido: {cmd}. Veja: clipforge help")
            return 2
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
