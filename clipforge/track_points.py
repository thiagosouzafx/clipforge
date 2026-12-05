"""Gerador de track.json (movimento horizontal suave da face) reutilizando YOLOv5n ONNX via clipforge.tracking."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .tracking import calculate_clip_tracking

DEFAULT_TRACKING_MODEL = Path(__file__).resolve().parent.parent / "models" / "tracking" / "yolov5n.onnx"


def generate_track_json(
    video_path: Path | str,
    out_json: Path | str,
    *,
    start_sec: float = 0.0,
    end_sec: float | None = None,
    fps_sample: float = 3.0,
    width: int = 1920,
    height: int = 1080,
) -> list[dict[str, Any]]:
    """Extrai pontos normalizados (t, cx, cy) usando detecção ONNX ou fallback central."""
    _ = height
    vid = Path(video_path).resolve()
    out = Path(out_json).resolve()
    points: list[dict[str, Any]] = []

    if vid.is_file() and DEFAULT_TRACKING_MODEL.is_file():
        try:
            res = calculate_clip_tracking(
                vid,
                start_seconds=start_sec,
                end_seconds=end_sec,
                sample_interval=round(1.0 / max(0.5, fps_sample), 3),
                model_path=DEFAULT_TRACKING_MODEL,
            )
            for kf in res.get("keyframes") or []:
                cx = max(0.15, min(0.85, float(kf["x"]) / max(1, width)))
                points.append({"t": round(float(kf["t"]), 3), "cx": round(cx, 4), "cy": 0.4})
        except Exception:
            points = []

    if not points:
        points = [{"t": 0.0, "cx": 0.5, "cy": 0.4}, {"t": 1.0, "cx": 0.5, "cy": 0.4}]

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(points, ensure_ascii=False, indent=2), encoding="utf-8")
    return points


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Gera track.json normalizado para composição Shortform ClipForge.")
    ap.add_argument("video", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=None)
    args = ap.parse_args(argv)
    pts = generate_track_json(args.video, args.out, start_sec=args.start, end_sec=args.end)
    print(json.dumps({"status": "executed", "points": len(pts), "artifact": str(args.out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
