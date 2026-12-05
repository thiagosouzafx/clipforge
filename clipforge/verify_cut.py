"""Auto-verificação numérica de cut.mp4 contra edl.json e jcut_timeline no ClipForge."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

POP_DB = -8.0
HOT_DB = -6.0
LEVEL_DROP_DB = 4.0


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    return float(out or 0.0)


def peak_db(path: Path, start: float, dur: float) -> float:
    if start < 0:
        dur += start
        start = 0.0
    if dur <= 0:
        return -99.0
    r = subprocess.run(
        ["ffmpeg", "-v", "info", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(path), "-vn", "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    m = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", r.stderr or "")
    return float(m.group(1)) if m else -99.0


def rms_db(path: Path, start: float, dur: float) -> float:
    if start < 0:
        dur += start
        start = 0.0
    if dur <= 0:
        return -99.0
    r = subprocess.run(
        ["ffmpeg", "-v", "info", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(path), "-vn", "-af", "astats=measure_perchannel=none", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    m = re.search(r"RMS level dB:\s*(-?[\d.]+|-?inf)", r.stderr or "")
    if not m or m.group(1) == "-inf":
        return -99.0
    return float(m.group(1))


def audio_scan(path: Path, min_silence: float) -> tuple[list[tuple[float, float]], float, float]:
    r = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(path), "-vn", "-af", f"silencedetect=noise=-35dB:d={min_silence},astats=measure_perchannel=none", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    err = r.stderr or ""
    silences: list[tuple[float, float]] = []
    cur: float | None = None
    for line in err.splitlines():
        ms = re.search(r"silence_start:\s*(-?[\d.]+)", line)
        me = re.search(r"silence_end:\s*(-?[\d.]+)", line)
        if ms:
            cur = float(ms.group(1))
        elif me and cur is not None:
            silences.append((cur, float(me.group(1))))
            cur = None
    mp = re.search(r"Peak level dB:\s*(-?[\d.]+|-?inf)", err)
    peak = float(mp.group(1)) if (mp and mp.group(1) != "-inf") else -99.0
    mf = re.search(r"Flat factor:\s*([\d.]+)", err)
    flat = float(mf.group(1)) if mf else 0.0
    return silences, peak, flat


def black_scan(path: Path) -> list[tuple[float, float]]:
    r = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(path), "-an", "-vf", "blackdetect=d=0.05:pix_th=0.10", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return [(float(m.group(1)), float(m.group(2))) for m in re.finditer(r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)", r.stderr or "")]


def verify_cut(edl_path: Path | str, video_path: Path | str, *, min_silence: float = 0.5) -> dict[str, Any]:
    edl = json.loads(Path(edl_path).read_text(encoding="utf-8-sig"))
    video = Path(video_path)
    ranges = edl.get("ranges") or []
    jt = edl.get("jcut_timeline") or []
    jcut = len(jt) == len(ranges) and len(jt) > 0

    if jcut:
        out_spans = [(float(j["video_start_in_output"]), float(j["video_duration"])) for j in jt]
        expected = sum(float(j["video_duration"]) for j in jt)
        junctions = [float(j["video_start_in_output"]) for j in jt[1:]]
        aud_seams = [
            (float(j["audio_start_in_output"]), float(jt[i]["audio_start_in_output"]) + float(jt[i]["audio_duration"]))
            for i, j in enumerate(jt[1:])
        ]
    else:
        durs = [float(r["end"]) - float(r["start"]) for r in ranges]
        expected = sum(durs)
        out_spans = []
        t = 0.0
        for d in durs:
            out_spans.append((t, d))
            t += d
        junctions = [s for s, _ in out_spans[1:]]
        aud_seams = []

    actual = probe_duration(video)
    with ThreadPoolExecutor(max_workers=6) as ex:
        pre_f = [ex.submit(peak_db, video, j - 0.13, 0.08) for j in junctions]
        jct_f = [ex.submit(peak_db, video, j - 0.015, 0.03) for j in junctions]
        post_f = [ex.submit(peak_db, video, j + 0.05, 0.08) for j in junctions]
        sil_f = ex.submit(audio_scan, video, min_silence)
        blk_f = ex.submit(black_scan, video)
        rms_f = [ex.submit(rms_db, video, s, d) for s, d in out_spans]
        pres = [f.result() for f in pre_f]
        jcts = [f.result() for f in jct_f]
        posts = [f.result() for f in post_f]
        silences, peak, flat = sil_f.result()
        blacks = blk_f.result()
        rmss = [f.result() for f in rms_f]

    flags = 0
    j_rows: list[dict[str, Any]] = []
    for i, j in enumerate(junctions):
        verdicts: list[str] = []
        if jcut:
            a_in, prev_end = aud_seams[i]
            lap = prev_end - a_in
            verdicts.append(f"GAP-{abs(lap) * 1000:.0f}ms" if lap <= 0 else f"encavalado {lap * 1000:.0f}ms")
        else:
            if jcts[i] > POP_DB:
                verdicts.append("POP?")
            if pres[i] > HOT_DB:
                verdicts.append("HOT-TAIL")
            if posts[i] > HOT_DB:
                verdicts.append("HOT-HEAD")
        if any(x.startswith(("POP", "HOT", "GAP")) for x in verdicts):
            flags += 1
        j_rows.append({"n": i + 1, "t": round(j, 3), "pre_db": pres[i], "jct_db": jcts[i], "post_db": posts[i], "verdict": " ".join(verdicts) or "ok"})

    sil_rows = []
    for s, e in silences:
        if e < 0.4 or s > actual - 0.4:
            continue
        near = min(junctions, key=lambda j: abs(j - (s + e) / 2)) if junctions else None
        near_i = junctions.index(near) + 1 if near is not None and abs(near - (s + e) / 2) < 1.5 else None
        sil_rows.append({"start": round(s, 2), "end": round(e, 2), "near_junction": near_i})
        flags += 1

    valid_rms = [x for x in rmss if x > -90]
    ref_rms = sorted(valid_rms)[len(valid_rms) // 2] if valid_rms else -99.0
    level_rows = []
    for i, x in enumerate(rmss):
        delta = x - ref_rms
        low = x > -90 and delta <= -LEVEL_DROP_DB
        if low:
            flags += 1
        level_rows.append({"index": i, "rms_db": round(x, 1), "delta_db": round(delta, 1), "verdict": "LOW-LEVEL" if low else "ok"})

    dur_ok = abs(actual - expected) <= 0.5
    if not dur_ok:
        flags += 1
    clip_bad = flat > 0.001 or peak >= -0.1
    if clip_bad:
        flags += 1
    flags += len(blacks)

    return {
        "expected_s": round(expected, 2),
        "actual_s": round(actual, 2),
        "duration_ok": dur_ok,
        "peak_db": peak,
        "flat_factor": flat,
        "jcut": jcut,
        "junctions": j_rows,
        "silences": sil_rows,
        "range_levels": level_rows,
        "black": [{"start": s, "end": e} for s, e in blacks],
        "flags": flags,
        "clean": flags == 0,
        "ok": flags == 0,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verifica numericamente a qualidade do cut.mp4.")
    ap.add_argument("edl", type=Path)
    ap.add_argument("video", type=Path)
    ap.add_argument("--min-silence", type=float, default=0.5)
    args = ap.parse_args(argv)
    rep = verify_cut(args.edl, args.video, min_silence=args.min_silence)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if rep["clean"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
