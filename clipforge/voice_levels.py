"""Mapa de intensidade da fala (RMS por janela de ~21 ms) relativo ao próprio falante no ClipForge."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

import numpy as np

DEFAULT_DROP_DB = 5.0
MIN_RUN_S = 0.25


def rms_timeline(video: Path | str, *, start: float | None = None, end: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Retorna (times, rms_dbfs) em passos de ~21 ms via FFmpeg astats/ametadata."""
    cmd = ["ffmpeg", "-v", "error"]
    offset = 0.0
    if start is not None and start > 0:
        offset = float(start)
        cmd += ["-ss", f"{offset:.4f}"]
    if end is not None and end > offset:
        cmd += ["-t", f"{float(end) - offset:.4f}"]
    cmd += [
        "-i", str(video),
        "-af", "astats=metadata=1:reset=1,ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-",
        "-vn", "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg falhou em rms_timeline ({Path(video).name}): {proc.stderr[-800:]}")

    times: list[float] = []
    levels: list[float] = []
    pending_t: float | None = None
    for line in proc.stdout.splitlines():
        if line.startswith("frame:"):
            m = re.search(r"pts_time:([0-9.]+)", line)
            pending_t = (offset + float(m.group(1))) if m else None
        elif "RMS_level=" in line and pending_t is not None:
            raw = line.split("=", 1)[1].strip()
            try:
                v = float(raw)
            except ValueError:
                v = -120.0
            if not math.isfinite(v):
                v = -120.0
            times.append(pending_t)
            levels.append(max(v, -120.0))
            pending_t = None

    if not times:
        return np.asarray([], dtype=np.float64), np.asarray([], dtype=np.float64)
    return np.asarray(times, dtype=np.float64), np.asarray(levels, dtype=np.float64)


def estimate_floor(levels: np.ndarray) -> float:
    """Gate adaptativo (Ridler-Calvard intermeans) separando ruído de sala e fala."""
    if levels.size == 0:
        return -60.0
    t = float(levels.mean())
    for _ in range(60):
        lo, hi = levels[levels < t], levels[levels >= t]
        if lo.size == 0 or hi.size == 0:
            break
        t_new = (float(lo.mean()) + float(hi.mean())) / 2.0
        if abs(t_new - t) < 0.01:
            t = t_new
            break
        t = t_new

    speech = levels[levels > t]
    if speech.size:
        med = float(np.percentile(speech, 50))
        t = min(max(t, med - 32.0), med - 12.0)
    return max(t, -70.0)


def phrase_level(levels: np.ndarray, floor_db: float) -> float | None:
    """P75 dos quadros acima do piso (acompanha corpo vocálico sustentado sem distorção por plosivas)."""
    speech = levels[levels > floor_db]
    if speech.size == 0:
        return None
    return float(np.percentile(speech, 75))


def audit_ranges_levels(
    video: Path | str,
    ranges: list[dict[str, Any]],
    *,
    drop_db: float = DEFAULT_DROP_DB,
) -> dict[str, Any]:
    """Audita cada take contra o nível típico (mediana) da fala na própria gravação ou janela."""
    if not ranges:
        return {"median_db": None, "floor_db": None, "ranges": []}
    min_s = max(0.0, min(float(r["start"]) for r in ranges) - 5.0)
    max_e = max(float(r["end"]) for r in ranges) + 5.0
    times, levels = rms_timeline(video, start=min_s, end=max_e)
    if times.size == 0:
        return {"median_db": None, "floor_db": None, "ranges": []}
    floor_db = estimate_floor(levels)
    speech_all = levels[levels > floor_db]
    median_db = float(np.percentile(speech_all, 75)) if speech_all.size else float(np.median(levels))

    audited: list[dict[str, Any]] = []
    for idx, r in enumerate(ranges):
        a, b = float(r["start"]), float(r["end"])
        mask = (times >= a) & (times <= b)
        lvl = phrase_level(levels[mask], floor_db)
        if lvl is None:
            audited.append({"index": idx, "start": a, "end": b, "level_db": None, "delta_db": 0.0, "suggested_gain_db": 0.0, "low": False})
            continue
        delta = lvl - median_db
        low = delta <= -abs(drop_db)
        gain = round(min(10.0, max(0.0, -delta - 1.5)), 2) if low else 0.0
        audited.append({
            "index": idx,
            "start": a,
            "end": b,
            "level_db": round(lvl, 2),
            "delta_db": round(delta, 2),
            "suggested_gain_db": gain,
            "low": low,
        })
    return {
        "median_db": round(median_db, 2),
        "floor_db": round(floor_db, 2),
        "ranges": audited,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Audita níveis relativos de fala em faixas EDL.")
    ap.add_argument("video", type=Path)
    ap.add_argument("--edl", type=Path)
    ap.add_argument("--drop-db", type=float, default=DEFAULT_DROP_DB)
    args = ap.parse_args(argv)
    if not args.video.is_file():
        return 1
    ranges = json.loads(args.edl.read_text(encoding="utf-8-sig")).get("ranges", []) if args.edl else []
    print(json.dumps(audit_ranges_levels(args.video, ranges, drop_db=args.drop_db), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
