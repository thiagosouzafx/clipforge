"""Regiões acústicas de fala via FFmpeg silencedetect e snap automático de bordas para ClipForge."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys
from typing import Any


DEFAULT_NOISE_DB = "-33dB"
DEFAULT_MIN_SILENCE = 0.10
DEFAULT_MIN_SPEECH = 0.15
DEFAULT_LEAD_PAD = 0.030
DEFAULT_TRAIL_PAD = 0.060


def probe_duration(video: Path | str) -> float:
    out = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=nokey=1:noprint_wrappers=1", str(video),
        ],
        capture_output=True,
        text=True,
    ).stdout.strip()
    try:
        return float(out or 0.0)
    except ValueError:
        return 0.0


def detect_silences(
    video: Path | str,
    noise: str = DEFAULT_NOISE_DB,
    min_silence: float = DEFAULT_MIN_SILENCE,
    *,
    start: float | None = None,
    end: float | None = None,
) -> list[tuple[float, float]]:
    """Detecta silêncios em segundos absolutos da mídia usando silencedetect."""
    cmd = ["ffmpeg", "-hide_banner"]
    offset = 0.0
    if start is not None and start > 0:
        offset = float(start)
        cmd += ["-ss", f"{offset:.4f}"]
    if end is not None and end > offset:
        cmd += ["-t", f"{float(end) - offset:.4f}"]
    cmd += [
        "-i", str(video),
        "-af", f"silencedetect=noise={noise}:d={min_silence}",
        "-vn", "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    text = proc.stderr or ""
    starts = [offset + float(m) for m in re.findall(r"silence_start:\s*([\d.]+)", text)]
    ends = [offset + float(m) for m in re.findall(r"silence_end:\s*([\d.]+)", text)]
    pairs: list[tuple[float, float]] = []
    ei = 0
    for s in starts:
        while ei < len(ends) and ends[ei] <= s:
            ei += 1
        e = ends[ei] if ei < len(ends) else s
        pairs.append((s, e))
    return pairs


def speech_regions(
    video: Path | str,
    noise: str = DEFAULT_NOISE_DB,
    min_silence: float = DEFAULT_MIN_SILENCE,
    min_speech: float = DEFAULT_MIN_SPEECH,
    *,
    start: float | None = None,
    end: float | None = None,
) -> list[tuple[float, float]]:
    """Complemento dos silêncios = intervalos reais de fala (a verdade acústica para bordas)."""
    total_dur = probe_duration(video)
    win_start = max(0.0, float(start or 0.0))
    win_end = min(total_dur, float(end)) if (end is not None and total_dur > 0) else (float(end) if end is not None else total_dur)
    if win_end <= win_start:
        return []

    silences = detect_silences(video, noise, min_silence, start=win_start, end=win_end)
    regions: list[tuple[float, float]] = []
    cursor = win_start
    for s_start, s_end in silences:
        if s_start > cursor:
            regions.append((cursor, s_start))
        cursor = max(cursor, s_end)
    if cursor < win_end:
        regions.append((cursor, win_end))
    return [(round(a, 4), round(b, 4)) for a, b in regions if (b - a) >= min_speech]


def _nearest_rms_valley(
    video: Path | str,
    edge: float,
    *,
    side: str = "end",
    forward: float = 0.28,
    back: float = 0.06,
) -> float | None:
    """Encontra o vale acústico (~21 ms) direcionado para não cortar sílabas na borda."""
    try:
        from .voice_levels import rms_timeline
        if side == "start":
            w0, w1 = max(0.0, float(edge) - forward), float(edge) + back
        else:
            w0, w1 = max(0.0, float(edge) - back), float(edge) + forward
        times, levels = rms_timeline(video, start=w0, end=w1)
        if times.size < 3:
            return None
        ref_peak = float(sorted(levels)[max(0, int(len(levels) * 0.75))])
        idx = int(levels.argmin())
        min_db = float(levels[idx])
        if min_db <= -28.0 or (ref_peak - min_db) >= 6.0:
            return round(float(times[idx]), 3)
        # Fallback simétrico caso nenhum vale esteja no lado preferencial
        fw0, fw1 = max(0.0, float(edge) - forward), float(edge) + forward
        ftimes, flevels = rms_timeline(video, start=fw0, end=fw1)
        if ftimes.size < 3:
            return None
        fidx = int(flevels.argmin())
        fmin = float(flevels[fidx])
        fref = float(sorted(flevels)[max(0, int(len(flevels) * 0.75))])
        if fmin <= -28.0 or (fref - fmin) >= 6.0:
            return round(float(ftimes[fidx]), 3)
        return None
    except Exception:
        return None


def snap_range_to_speech(
    video: Path | str,
    start: float,
    end: float,
    *,
    regions: list[tuple[float, float]] | None = None,
    search_window: float = 0.45,
    lead_pad: float = DEFAULT_LEAD_PAD,
    trail_pad: float = DEFAULT_TRAIL_PAD,
    noise: str = DEFAULT_NOISE_DB,
    min_silence: float = DEFAULT_MIN_SILENCE,
) -> dict[str, Any]:
    """Alinha início e fim ao silêncio próximo ou ao vale acústico de 21 ms entre palavras."""
    total_dur = probe_duration(video)
    w_start = max(0.0, float(start) - search_window)
    w_end = float(end) + search_window
    if total_dur > 0:
        w_end = min(total_dur, w_end)

    regs = regions
    if regs is None:
        regs = speech_regions(video, noise=noise, min_silence=min_silence, start=w_start, end=w_end)

    cand_starts = [
        a for a, b in regs
        if abs(a - start) <= search_window and b > start and (a <= 0.015 or abs(a - w_start) > 0.015)
    ] if regs else []
    new_start = float(start)
    if cand_starts:
        best_a = min(cand_starts, key=lambda a: abs(a - start))
        new_start = max(0.0, best_a - lead_pad)
    else:
        valley_s = _nearest_rms_valley(video, start, side="start")
        if valley_s is not None:
            new_start = max(0.0, valley_s)

    cand_ends = [
        b for a, b in regs
        if abs(b - end) <= search_window and a < end
        and (abs(b - w_end) > 0.015 or (total_dur > 0 and abs(b - total_dur) <= 0.015))
    ] if regs else []
    new_end = float(end)
    if cand_ends:
        best_b = min(cand_ends, key=lambda b: abs(b - end))
        new_end = best_b + trail_pad
        if total_dur > 0:
            new_end = min(total_dur, new_end)
    else:
        valley_e = _nearest_rms_valley(video, end, side="end")
        if valley_e is not None:
            new_end = min(total_dur, valley_e + 0.015) if total_dur > 0 else (valley_e + 0.015)

    # Fallback se início ficou dentro de fala contínua sem onset: recua ou mantém se válido
    if new_end <= new_start + 0.2:
        s_fb, e_fb = round(float(start), 3), round(float(end), 3)
        return {
            "start": s_fb,
            "end": e_fb,
            "snapped_start": s_fb,
            "snapped_end": e_fb,
            "start_delta_ms": 0.0,
            "end_delta_ms": 0.0,
            "snapped": False,
        }

    s_out = round(new_start, 3)
    e_out = round(new_end, 3)
    return {
        "start": s_out,
        "end": e_out,
        "snapped_start": s_out,
        "snapped_end": e_out,
        "start_delta_ms": round((s_out - float(start)) * 1000.0, 1),
        "end_delta_ms": round((e_out - float(end)) * 1000.0, 1),
        "snapped": abs(s_out - float(start)) >= 0.005 or abs(e_out - float(end)) >= 0.005,
    }


def split_ranges_on_silences(
    video: Path | str,
    ranges: list[dict[str, Any]],
    *,
    min_pause: float = 0.45,
    noise: str = DEFAULT_NOISE_DB,
    keep_pad: float = 0.07,
    min_take_dur: float = 0.35,
) -> list[dict[str, Any]]:
    """Divide opcionalmente trechos nas pausas internas >= min_pause para gerar takes dinâmicos (J-cut)."""
    out: list[dict[str, Any]] = []
    for idx, r in enumerate(ranges):
        s0, s1 = float(r["start"]), float(r["end"])
        base_beat = str(r.get("beat") or f"take {idx + 1}").strip()
        src_name = str(r.get("source") or "main")
        sils = detect_silences(video, noise=noise, min_silence=min_pause, start=s0, end=s1)
        cuts: list[tuple[float, float]] = [
            (a, b) for a, b in sils
            if (b - a) >= min_pause and a > s0 + min_take_dur and b < s1 - min_take_dur
        ]
        if not cuts:
            out.append({"source": src_name, "start": round(s0, 3), "end": round(s1, 3), "beat": base_beat})
            continue

        cur = s0
        part = 1
        for sil_a, sil_b in cuts:
            seg_end = min(s1, sil_a + keep_pad)
            if seg_end - cur >= min_take_dur:
                sp = snap_range_to_speech(video, cur, seg_end)
                a_s, a_e = (sp["start"], sp["end"]) if (sp["end"] - sp["start"] >= min_take_dur) else (cur, seg_end)
                out.append({
                    "source": src_name,
                    "start": round(a_s, 3),
                    "end": round(a_e, 3),
                    "beat": f"{base_beat} · p{part}",
                })
                part += 1
            cur = max(cur + 0.1, sil_b - keep_pad)
        if s1 - cur >= min_take_dur:
            sp = snap_range_to_speech(video, cur, s1)
            a_s, a_e = (sp["start"], sp["end"]) if (sp["end"] - sp["start"] >= min_take_dur) else (cur, s1)
            out.append({
                "source": src_name,
                "start": round(a_s, 3),
                "end": round(a_e, 3),
                "beat": f"{base_beat} · p{part}",
            })
    return out or ranges


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Lista regiões acústicas de fala via silencedetect.")
    ap.add_argument("video", type=Path)
    ap.add_argument("--noise", default=DEFAULT_NOISE_DB)
    ap.add_argument("--min-silence", type=float, default=DEFAULT_MIN_SILENCE)
    ap.add_argument("--min-speech", type=float, default=DEFAULT_MIN_SPEECH)
    ap.add_argument("--start", type=float, default=None)
    ap.add_argument("--end", type=float, default=None)
    args = ap.parse_args(argv)
    if not args.video.is_file():
        print(f"Arquivo não encontrado: {args.video}", file=sys.stderr)
        return 1
    for a, b in speech_regions(
        args.video, noise=args.noise, min_silence=args.min_silence,
        min_speech=args.min_speech, start=args.start, end=args.end,
    ):
        print(f"  {a:8.2f} -> {b:8.2f}   ({b - a:5.2f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
