"""Layout de pastas do job.

    <job>/                       só o estado essencial (source.json, transcript.json, map.md, edit-plan.json,
                                 dress.json, production-state.json e outros JSON pequenos de estado)
    <job>/entrega/               o que se publica: <nn>-<titulo>.mp4, a capa .png e textos-para-postagem.txt
    <job>/_trabalho/             tudo que pode ser apagado e regenerado: proxies, previews, sfx, tracking,
                                 masters, renders técnicos, logs, backups, histórico de undo, áudio extraído…

`python -m clipforge.clean --job-dir <job>` apaga _trabalho/ (com confirmação). Jobs antigos, ainda com as
pastas na raiz, continuam funcionando: `work()` usa o caminho antigo enquanto ele existir e o novo não.
`python -m clipforge.jobpaths migrate --job-dir <job>` move para o layout novo (só move, não apaga).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

WORK = "_trabalho"
DELIVERY = "entrega"
# Dentro de entrega/: cópias dos renders de cortes reabertos para edição (a entrega nova não mexe nelas).
VERSIONS_DIR = "versões anteriores"
ROOT = Path(__file__).resolve().parent.parent


def launcher() -> str:
    """Comando do ClipForge para colar em qualquer shell (PowerShell, cmd, bash): caminho absoluto com '/'."""
    import os

    exe = ROOT / ("clipforge.cmd" if os.name == "nt" else "clipforge.sh")
    cmd = exe.as_posix()
    return f'"{cmd}"' if " " in cmd else cmd



def arg(path: Path | str) -> str:
    """Caminho para colar num comando: com '/' e entre aspas se tiver espaço (PowerShell, cmd, bash e zsh)."""
    text = path.as_posix() if isinstance(path, Path) else path
    return f'"{text}"' if " " in text else text


# nome no layout novo (dentro de _trabalho) -> caminho antigo relativo à raiz do job
LEGACY = {
    "proxies": "proxies",
    "preview": "preview",
    "sfx": "sfx",
    "packs": "packs",
    "render-public": "render-public",
    "review-samples": "review-samples",
    "contact-sheets": "contact-sheets",
    "adjustments": "adjustments",
    "historico": ".history",
    "renders-tecnico": "renders/_tecnico",
    "audio.wav": "audio.wav",
    "render/render-approved.log": "render-approved.log",
    "render/render-progress.json": "render-progress.json",
    "render/render-thumb.jpg": "render-thumb.jpg",
    "logs/review_panel.log": "review_panel.log",
    "logs/review_panel.err.log": "review_panel.err.log",
    "logs/next.log": "next.log",
}


def work(job: Path | str, name: str = "") -> Path:
    """Caminho de trabalho (apagável). Job ainda não migrado (sem _trabalho/ e com a pasta antiga) usa o antigo."""
    job = Path(job)
    new = job / WORK / name if name else job / WORK
    if not name or (job / WORK).exists():
        return new
    head, _, rest = name.partition("/")
    legacy_rel = LEGACY.get(name) or (LEGACY[head] + ("/" + rest if rest else "") if head in LEGACY else None)
    if legacy_rel:
        legacy = job / legacy_rel
        if legacy.exists() or (job / LEGACY.get(head, legacy_rel)).exists():
            return legacy
    return new


def delivery(job: Path | str) -> Path:
    return Path(job) / DELIVERY


def dir_size(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024  # type: ignore[assignment]
    return f"{n} B"


def _rewrite_paths(job: Path, moves: list[tuple[Path, Path]]) -> list[str]:
    """Atualiza caminhos absolutos gravados em JSON de estado (campos operacionais, sem hash de aprovação)."""
    touched = []
    for f in list(job.glob("*.json")):
        text = f.read_text(encoding="utf-8")
        new = text
        for old, dst in moves:
            for o, d in ((str(old), str(dst)), (old.as_posix(), dst.as_posix())):
                new = new.replace(json.dumps(o)[1:-1], json.dumps(d)[1:-1])
        if new != text:
            f.write_text(new, encoding="utf-8")
            touched.append(f.name)
    return touched


def migrate(job: Path | str, *, dry_run: bool = False) -> dict:
    """Move pastas/arquivos de trabalho da raiz para _trabalho/ e a entrega para entrega/. Não apaga nada."""
    job = Path(job).resolve()
    moves: list[tuple[Path, Path]] = []
    for new_rel, old_rel in LEGACY.items():
        src, dst = job / old_rel, job / WORK / new_rel
        if src.exists() and not dst.exists():
            moves.append((src, dst))
    for b in sorted(job.glob("backup-*")):
        moves.append((b, job / WORK / "backups" / b.name))
    renders = job / "renders"
    entregas = sorted(renders.glob("entrega-*"), key=lambda p: p.stat().st_mtime) if renders.is_dir() else []
    if entregas and not delivery(job).exists():
        moves.append((entregas[-1], delivery(job)))
    for old in entregas[:-1]:
        moves.append((old, job / WORK / "entregas-antigas" / old.name))
    if not dry_run:
        for src, dst in moves:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
        touched = _rewrite_paths(job, moves)
        if renders.is_dir():
            rest = [p for p in renders.rglob("*")]
            if not rest:
                renders.rmdir()
            else:
                (job / WORK / "renders-antigos").mkdir(parents=True, exist_ok=True)
                shutil.move(str(renders), str(job / WORK / "renders-antigos" / "renders"))
    else:
        touched = []
    return {"moves": [(str(a.relative_to(job)), str(b.relative_to(job))) for a, b in moves], "json": touched}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m clipforge.jobpaths")
    ap.add_argument("command", choices=("migrate",))
    ap.add_argument("--job-dir", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    res = migrate(args.job_dir, dry_run=args.dry_run)
    for a, b in res["moves"]:
        print(f"{a}  ->  {b}")
    if res["json"]:
        print("caminhos atualizados em:", ", ".join(res["json"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
