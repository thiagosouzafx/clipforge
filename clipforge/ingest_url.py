"""Baixa fontes por URL (YouTube e compatíveis) via yt-dlp com suporte a --section e simulação."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any


def parse_time(value: str) -> float:
    parts = value.strip().split(":")
    try:
        if len(parts) == 1:
            return float(parts[0])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except ValueError:
        pass
    raise ValueError(f"Tempo inválido: {value!r} (esperado SS, MM:SS ou HH:MM:SS)")


def parse_section(value: str) -> str:
    """Converte '12:00-25:30' ou '44:10-' para sintaxe '--download-sections' do yt-dlp ('*720.00-1530.00')."""
    if "-" not in value:
        raise ValueError(f"--section exige START-END (END opcional): {value!r}")
    a, _, b = value.partition("-")
    if not a.strip():
        raise ValueError("--section exige um tempo inicial")
    start = parse_time(a)
    end = "inf" if not b.strip() else f"{parse_time(b):.2f}"
    return f"*{start:.2f}-{end}"


def _yt_dlp_cmd() -> list[str]:
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]
    try:
        import yt_dlp  # noqa: F401
        return [sys.executable, "-m", "yt_dlp"]
    except ImportError as err:
        raise RuntimeError("yt-dlp não instalado no ambiente Python do ClipForge (.venv).") from err


def probe_downloaded_media(path: Path) -> dict[str, Any]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    data = json.loads(out.stdout or "{}")
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    return {
        "duration_s": round(float(data.get("format", {}).get("duration") or 0.0), 2),
        "width": v.get("width"),
        "height": v.get("height"),
    }


def download_url_source(
    url: str,
    dest_dir: Path | str,
    *,
    max_height: int = 1080,
    section: str | None = None,
    simulate: bool = False,
) -> dict[str, Any]:
    """Baixa mídia de uma URL para dest_dir com limite de resolução e suporte opcional a --section."""
    base_cmd = _yt_dlp_cmd()
    fmt = (
        f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]"
        f"/bv*[height<={max_height}]+ba/b[height<={max_height}]/bv+ba/b"
    )
    if simulate:
        cmd = [
            *base_cmd, "-f", fmt, "--no-playlist", "--skip-download",
            "--print", "%(title)s | %(uploader)s | %(duration_string)s | %(width)sx%(height)s | %(webpage_url)s",
            "--", url,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or f"yt-dlp retornou código {res.returncode}")
        return {"status": "simulated", "summary": (res.stdout or "").strip(), "url": url}

    dest = Path(dest_dir).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    cmd = [
        *base_cmd,
        "-N", "8",
        "-f", fmt,
        "--merge-output-format", "mp4",
        "--no-playlist",
        "--restrict-filenames",
        "--write-info-json",
        "-q", "--no-simulate",
        "--print", "after_move:filepath",
        "-o", str(dest / "%(title).60B.%(ext)s"),
    ]
    if section:
        cmd += ["--download-sections", parse_section(section), "--force-keyframes-at-cuts"]
    cmd += ["--", url]

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or f"yt-dlp falhou ({proc.returncode})").strip())
    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    if not lines:
        raise RuntimeError("yt-dlp concluiu sem informar o caminho do arquivo baixado.")
    out_path = Path(lines[-1]).resolve()
    meta = probe_downloaded_media(out_path) if out_path.is_file() else {}
    return {
        "status": "downloaded",
        "path": str(out_path),
        "url": url,
        **meta,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Baixa fonte de URL (YouTube etc.) para o ClipForge via yt-dlp.")
    ap.add_argument("url")
    ap.add_argument("--dest", type=Path, default=Path("downloads"), help="Diretório de destino")
    ap.add_argument("--max-height", type=int, default=1080)
    ap.add_argument("--section", type=str, default=None, help="Trecho START-END (ex.: 12:00-25:30)")
    ap.add_argument("--simulate", action="store_true", help="Consulta metadados sem baixar o vídeo")
    args = ap.parse_args(argv)
    try:
        res = download_url_source(
            args.url, args.dest, max_height=args.max_height, section=args.section, simulate=args.simulate
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except Exception as err:
        print(json.dumps({"status": "failed", "error": str(err)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
