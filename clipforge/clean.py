"""Limpa os arquivos de trabalho de um job: apaga <job>/_trabalho/ (proxies, previews, masters, renders
técnicos, logs, backups…). A raiz (estado: plano, transcrição, mapa) e a entrega/ ficam intactas.

    python -m clipforge.clean --job-dir <job> [--keep-history] [--yes]

Também remove os masters antigos que versões anteriores deixavam em <workspace>/public/production/<job>.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import Any

from .jobpaths import LEGACY, WORK, dir_size, human, work

KEEP_HISTORY = "historico"
# Pastas de trabalho que guardam ESTADO de edição em JSON (edl, meta do dress, tracking, recibos de ajuste):
# delas só sai a mídia (cut.mp4, ondas, stills); os .json ficam e o painel regenera o resto sob demanda.
STATEFUL = {"preview", "adjustments"}


def _legacy_master_dir(job: Path, workspace: Path | None) -> Path | None:
    if workspace is None:
        return None
    from .production import digest
    ns = digest(str((job / "edit-plan.json").resolve()))[:12]
    d = workspace / "public" / "production" / ns
    return d if d.is_dir() else None


def targets(job: Path | str, *, keep_history: bool = False, workspace: Path | None = None) -> list[Path]:
    job = Path(job)
    out: list[Path] = []
    w = work(job)
    if w.is_dir():
        tops = [(p.name, p) for p in w.iterdir()]
    else:  # job antigo, ainda não migrado
        tops = [(name, job / old) for name, old in LEGACY.items() if "/" not in name and (job / old).exists()]
        tops += [(p.name, p) for p in sorted(job.glob("backup-*"))]
        tops += [(name, job / old) for name, old in LEGACY.items() if "/" in name and (job / old).exists()]
    for name, p in tops:
        if keep_history and name == KEEP_HISTORY:
            continue
        if name in STATEFUL and p.is_dir():
            out += [f for f in p.rglob("*") if f.is_file() and f.suffix.lower() != ".json"]
        else:
            out.append(p)
    lm = _legacy_master_dir(job, workspace)
    if lm:
        out.append(lm)
    return out


def plan(job: Path | str, *, keep_history: bool = False, workspace: Path | None = None) -> dict[str, Any]:
    items = targets(job, keep_history=keep_history, workspace=workspace)
    size = sum(dir_size(p) for p in items)
    return {"items": [str(p) for p in items], "bytes": size, "human": human(size)}


def clean(job: Path | str, *, keep_history: bool = False, workspace: Path | None = None) -> dict[str, Any]:
    info = plan(job, keep_history=keep_history, workspace=workspace)
    failed = []
    for p in map(Path, info["items"]):
        try:
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink(missing_ok=True)
        except OSError as err:
            failed.append(f"{p}: {err}")
    return {**info, "failed": failed}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m clipforge.clean", description=__doc__)
    ap.add_argument("--job-dir", required=True, type=Path)
    ap.add_argument("--workspace", type=Path, default=Path(__file__).resolve().parent.parent)
    ap.add_argument("--keep-history", action="store_true", help="mantém o histórico de desfazer/refazer")
    ap.add_argument("--yes", action="store_true", help="não pergunta")
    args = ap.parse_args(argv)
    info = plan(args.job_dir, keep_history=args.keep_history, workspace=args.workspace)
    if not info["items"]:
        print("Nada para limpar.")
        return 0
    for p in info["items"]:
        print("  " + p)
    print(f"Total: {info['human']} em {WORK}/ (a raiz do job e a entrega/ ficam).")
    if not args.yes and input("Apagar? [s/N] ").strip().lower() not in ("s", "sim", "y", "yes"):
        print("Cancelado.")
        return 1
    res = clean(args.job_dir, keep_history=args.keep_history, workspace=args.workspace)
    for f in res["failed"]:
        print("falhou:", f)
    print(f"Liberado: {res['human']}.")
    return 0 if not res["failed"] else 2


if __name__ == "__main__":
    sys.exit(main())
