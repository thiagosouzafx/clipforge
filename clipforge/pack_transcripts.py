"""Empacota transcript.json do ClipForge em takes_packed.md numerado com pausas e alerta de volume."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from .runtime import read_json
from .voice_levels import estimate_floor, phrase_level, rms_timeline


def _fmt_time(sec: float) -> str:
    return f"{float(sec):07.2f}"


def build_takes_packed(
    transcript: dict[str, Any],
    *,
    video_path: Path | None = None,
    silence_threshold: float = 0.45,
    drop_db: float = 5.0,
) -> tuple[str, list[dict[str, Any]]]:
    """Constrói takes numerados por frase respeitando pausas acústicas e variação de speaker/nível."""
    segments = transcript.get("segments") or []
    takes: list[dict[str, Any]] = []

    for seg in segments:
        words = seg.get("words") or []
        speaker = seg.get("speaker")
        if not words:
            s0 = float(seg.get("source_start", seg.get("start", 0.0)))
            s1 = float(seg.get("source_end", seg.get("end", s0)))
            txt = (seg.get("text") or "").strip()
            if txt and s1 > s0:
                takes.append({"n": len(takes) + 1, "start": s0, "end": s1, "speaker": speaker, "text": txt, "segment_id": seg.get("id")})
            continue

        cur: list[dict[str, Any]] = []
        for idx, w in enumerate(words):
            txt = (w.get("word") or w.get("text") or "").strip()
            if not txt:
                continue
            ws = float(w.get("source_start", w.get("start", 0.0)))
            we = float(w.get("source_end", w.get("end", ws)))
            if cur:
                prev_end = float(cur[-1].get("source_end", cur[-1].get("end", ws)))
                prev_txt = (cur[-1].get("word") or cur[-1].get("text") or "").strip()
                gap = ws - prev_end
                if gap >= silence_threshold or (prev_txt.endswith((".", "!", "?")) and gap >= 0.18):
                    takes.append({
                        "n": len(takes) + 1,
                        "start": float(cur[0].get("source_start", cur[0].get("start", 0.0))),
                        "end": prev_end,
                        "speaker": speaker,
                        "text": " ".join((x.get("word") or x.get("text") or "").strip() for x in cur),
                        "segment_id": seg.get("id"),
                    })
                    cur = []
            cur.append(w)

        if cur:
            takes.append({
                "n": len(takes) + 1,
                "start": float(cur[0].get("source_start", cur[0].get("start", 0.0))),
                "end": float(cur[-1].get("source_end", cur[-1].get("end", 0.0))),
                "speaker": speaker,
                "text": " ".join((x.get("word") or x.get("text") or "").strip() for x in cur),
                "segment_id": seg.get("id"),
            })

    median_db: float | None = None
    if video_path is not None and video_path.is_file() and takes:
        try:
            times, levels = rms_timeline(video_path)
            if times.size:
                import numpy as np
                floor_db = estimate_floor(levels)
                speech = levels[levels > floor_db]
                median_db = float(np.percentile(speech, 75)) if speech.size else None
                if median_db is not None:
                    for tk in takes:
                        mask = (times >= tk["start"]) & (times <= tk["end"])
                        lvl = phrase_level(levels[mask], floor_db)
                        if lvl is not None:
                            delta = round(lvl - median_db, 1)
                            tk["level_db"] = round(lvl, 1)
                            tk["delta_db"] = delta
                            tk["low"] = delta <= -abs(drop_db)
        except Exception:
            pass

    lines = [
        "# takes_packed.md — Frases numeradas e limites acústicos",
        "",
        f"Total de frases/takes: {len(takes)}" + (f" · mediana de voz: {median_db:.1f} dBFS" if median_db is not None else ""),
        "",
    ]
    for tk in takes:
        spk = f" [{tk['speaker']}]" if tk.get("speaker") else ""
        low = f" [BAIXO {tk['delta_db']:+.1f}dB]" if tk.get("low") else ""
        lines.append(f"{tk['n']:03d} [{_fmt_time(tk['start'])}-{_fmt_time(tk['end'])}]{spk}{low} {tk['text']}")

    return "\n".join(lines) + "\n", takes


def write_takes_packed_for_job(job_dir: Path | str, *, with_levels: bool = False) -> Path:
    job = Path(job_dir).resolve()
    transcript = read_json(job / "transcript.json")
    source_path: Path | None = None
    if with_levels and (job / "edit-plan.json").is_file():
        plan = read_json(job / "edit-plan.json")
        cand = (job / plan["source"]["path"]).resolve()
        if cand.is_file():
            source_path = cand
    md_text, _ = build_takes_packed(transcript, video_path=source_path)
    out = job / "takes_packed.md"
    out.write_text(md_text, encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Gera takes_packed.md para o job ClipForge.")
    ap.add_argument("--job-dir", required=True, type=Path)
    ap.add_argument("--with-levels", action="store_true")
    args = ap.parse_args(argv)
    out = write_takes_packed_for_job(args.job_dir, with_levels=args.with_levels)
    print(json.dumps({"status": "executed", "artifact": str(out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
