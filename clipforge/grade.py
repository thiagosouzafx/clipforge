"""Auto-grade matemático por trecho e presets de cor neutros e calibrados para ClipForge."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile


PRESETS: dict[str, str] = {
    "apple_log": (
        "colorlevels=rimin=0.09:gimin=0.085:bimin=0.05:rimax=0.82:gimax=0.84:bimax=0.89,"
        "eq=contrast=1.42:saturation=1.26:gamma=0.94,"
        "hue=h=-9,"
        "colorbalance=rs=-0.07:bs=0.12:rm=-0.05:bm=0.06:rh=-0.02:bh=0.04"
    ),
    "subtle": "eq=contrast=1.03:saturation=0.98",
    "neutral_punch": (
        "eq=contrast=1.06:brightness=0.0:saturation=1.0,"
        "curves=master='0/0 0.25/0.23 0.75/0.77 1/1'"
    ),
    "warm_cinematic": (
        "eq=contrast=1.12:brightness=-0.02:saturation=0.88,"
        "colorbalance=rs=0.02:gs=0.0:bs=-0.03:rm=0.04:gm=0.01:bm=-0.02:rh=0.08:gh=0.02:bh=-0.05,"
        "curves=master='0/0 0.25/0.22 0.75/0.78 1/1'"
    ),
    "none": "",
}


def get_preset(name: str) -> str:
    if name not in PRESETS:
        raise KeyError(f"Preset desconhecido '{name}'. Disponíveis: {', '.join(sorted(PRESETS))}")
    return PRESETS[name]


def _sample_frame_stats(video: Path, start: float, duration: float, n_samples: int = 8) -> dict[str, float]:
    fps = max(0.5, min(n_samples / max(duration, 0.1), 10.0))
    with tempfile.NamedTemporaryFile(mode="w+", suffix=".txt", delete=False) as f:
        metadata_path = f.name
    escaped = metadata_path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-nostats",
                "-ss", f"{start:.3f}", "-i", str(video), "-t", f"{duration:.3f}",
                "-vf", f"fps={fps:.2f},signalstats,metadata=print:file='{escaped}'",
                "-f", "null", "-",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        y_avgs: list[float] = []
        y_mins: list[float] = []
        y_maxs: list[float] = []
        sat_avgs: list[float] = []
        bit_depth = 8

        def _val(line: str) -> float | None:
            try:
                return float(line.rsplit("=", 1)[1])
            except (ValueError, IndexError):
                return None

        with open(metadata_path, encoding="utf-8") as fh:
            for line in fh:
                s = line.strip()
                if "lavfi.signalstats.YBITDEPTH" in s:
                    v = _val(s)
                    if v is not None:
                        bit_depth = int(v)
                elif "lavfi.signalstats.YAVG" in s:
                    v = _val(s)
                    if v is not None:
                        y_avgs.append(v)
                elif "lavfi.signalstats.YMIN" in s:
                    v = _val(s)
                    if v is not None:
                        y_mins.append(v)
                elif "lavfi.signalstats.YMAX" in s:
                    v = _val(s)
                    if v is not None:
                        y_maxs.append(v)
                elif "lavfi.signalstats.SATAVG" in s:
                    v = _val(s)
                    if v is not None:
                        sat_avgs.append(v)

        if not y_avgs:
            return {"y_mean": 0.5, "y_std": 0.18, "sat_mean": 0.25}
        max_val = (2**bit_depth) - 1
        y_mean = (sum(y_avgs) / len(y_avgs)) / max_val
        y_range = (
            ((sum(y_maxs) / len(y_maxs)) - (sum(y_mins) / len(y_mins))) / max_val
            if y_maxs and y_mins else 0.7
        )
        sat_mean = ((sum(sat_avgs) / len(sat_avgs)) / max_val) if sat_avgs else 0.25
        return {"y_mean": y_mean, "y_std": y_range / 4.0, "sat_mean": sat_mean}
    finally:
        Path(metadata_path).unlink(missing_ok=True)


def auto_grade_for_clip(
    video: Path | str,
    start: float = 0.0,
    duration: float | None = None,
    verbose: bool = False,
) -> tuple[str, dict[str, float]]:
    """Analisa quadros da janela e gera correção sutil (contraste, gama e saturação limitados a ±8%)."""
    vid = Path(video)
    if duration is None:
        try:
            duration = float(subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(vid)],
                text=True,
            ).strip() or 10.0)
        except Exception:
            duration = 10.0
    stats = _sample_frame_stats(vid, float(start), float(duration))
    y_mean = stats["y_mean"]
    y_range = stats["y_std"] * 4.0
    sat_mean = stats["sat_mean"]

    if y_range < 0.65:
        t = max(0.0, min(1.0, (y_range - 0.50) / 0.15))
        contrast_adj = 1.08 - 0.05 * t
    else:
        contrast_adj = 1.03

    gamma_adj = 1.0
    if y_mean < 0.42:
        t = max(0.0, min(1.0, (y_mean - 0.30) / 0.12))
        gamma_adj = 1.10 - 0.08 * t
    elif y_mean > 0.60:
        gamma_adj = 0.97

    sat_adj = 0.98
    if sat_mean < 0.18:
        sat_adj = 1.04
    elif sat_mean > 0.38:
        sat_adj = 0.96

    contrast_adj = max(0.94, min(1.08, contrast_adj))
    gamma_adj = max(0.94, min(1.10, gamma_adj))
    sat_adj = max(0.94, min(1.06, sat_adj))

    parts: list[str] = []
    if abs(contrast_adj - 1.0) > 0.005:
        parts.append(f"contrast={contrast_adj:.3f}")
    if abs(gamma_adj - 1.0) > 0.005:
        parts.append(f"gamma={gamma_adj:.3f}")
    if abs(sat_adj - 1.0) > 0.005:
        parts.append(f"saturation={sat_adj:.3f}")
    flt = ("eq=" + ":".join(parts)) if parts else ""
    if verbose:
        print(f"auto-grade: y_mean={y_mean:.3f} y_range={y_range:.3f} sat={sat_mean:.3f} -> {flt or '(none)'}")
    return flt, stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Analisa cor e imprime filtro ou preset.")
    ap.add_argument("video", nargs="?", type=Path)
    ap.add_argument("--preset")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--duration", type=float, default=None)
    args = ap.parse_args(argv)
    if args.preset:
        print(get_preset(args.preset))
        return 0
    if args.video and args.video.is_file():
        flt, stats = auto_grade_for_clip(args.video, args.start, args.duration, verbose=True)
        print(json.dumps({"filter": flt, "stats": stats}, ensure_ascii=False))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
