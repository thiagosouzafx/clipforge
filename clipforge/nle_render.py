"""Motor NLE de renderização de cortes por takes com fades, auto-grade, HDR->SDR e J-cut para ClipForge."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

from .grade import auto_grade_for_clip, get_preset

HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}
WIDE_GAMUT_PRIMARIES = {"bt2020"}
WIDE_GAMUT_MATRICES = {"bt2020nc", "bt2020_ncl", "bt2020c", "bt2020_cl"}

TONEMAP_CHAIN = (
    "zscale=t=linear:npl=100,"
    "format=gbrpf32le,"
    "zscale=p=bt709,"
    "tonemap=tonemap=hable:desat=0,"
    "zscale=t=bt709:m=bt709:r=tv,"
    "format=yuv420p"
)

JCUT_LEAD_FRAMES = 5
JCUT_TAIL_TRIM_FRAMES = 2
LOUDNORM_I = -14.0
LOUDNORM_TP = -1.0
LOUDNORM_LRA = 11.0

VOICE_MASTER_CHAIN = (
    "highpass=f=80,"
    "equalizer=f=200:t=q:w=1.1:g=-2.5,"
    "acompressor=threshold=-20dB:ratio=3:attack=12:release=200:makeup=3:knee=6,"
    "equalizer=f=3200:t=q:w=1.6:g=2.5,"
    "treble=g=3:f=9000,"
    "deesser=i=0.35,"
    "alimiter=level_in=1:level_out=1:limit=0.95"
)

_FILTER_CACHE: dict[str, bool] = {}


def _has_filter(name: str) -> bool:
    if name not in _FILTER_CACHE:
        try:
            r = subprocess.run(["ffmpeg", "-hide_banner", "-h", f"filter={name}"], capture_output=True, text=True)
            _FILTER_CACHE[name] = (r.stdout or "").startswith(f"Filter {name}")
        except OSError:
            _FILTER_CACHE[name] = False
    return _FILTER_CACHE[name]


def resolve_path(maybe_path: str, base: Path) -> Path:
    p = Path(maybe_path)
    return p if p.is_absolute() else (base / p).resolve()


def resolve_grade_filter(grade_field: str | None) -> str:
    if not grade_field:
        return ""
    if grade_field == "auto":
        return "__AUTO__"
    if re.fullmatch(r"[a-zA-Z0-9_\-]+", grade_field):
        try:
            return get_preset(grade_field)
        except KeyError:
            return ""
    return grade_field


def _color_tags(video: Path) -> dict[str, str]:
    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=color_transfer,color_primaries,color_space,color_range",
                "-of", "default=noprint_wrappers=1", str(video),
            ],
            capture_output=True, text=True, check=True,
        ).stdout
    except subprocess.CalledProcessError:
        return {}
    tags: dict[str, str] = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            val = v.strip()
            tags[k.strip()] = "" if val in ("unknown", "N/A") else val
    return tags


def is_hdr_source(video: Path) -> bool:
    return _color_tags(video).get("color_transfer", "") in HDR_TRANSFERS


def hdr_chain(video: Path) -> str:
    if _has_filter("zscale"):
        return TONEMAP_CHAIN
    return (
        "scale=in_color_matrix=bt2020:in_range=tv:out_range=pc,"
        "colorspace=all=bt709:trc=bt709:range=tv,format=yuv420p"
    )


def wide_gamut_chain(video: Path) -> str:
    if is_hdr_source(video):
        return ""
    tags = _color_tags(video)
    prim = tags.get("color_primaries", "")
    mat = tags.get("color_space", "")
    if prim not in WIDE_GAMUT_PRIMARIES and mat not in WIDE_GAMUT_MATRICES:
        return ""
    in_range = "pc" if tags.get("color_range", "") == "pc" else "tv"
    return (
        f"colorspace=ispace={mat or 'bt2020nc'}:iprimaries={prim or 'bt2020'}"
        f":itrc=bt2020-10:irange={in_range}:space=bt709:primaries=bt709:trc=bt709:range=tv"
    )


def is_portrait_source(video: Path) -> bool:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(video)],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        w, h = map(int, out.split(",")[:2])
    except Exception:
        return False
    return h > w


def source_fps(video: Path) -> float:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate", "-of", "default=noprint_wrappers=1:nokey=1", str(video)],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        num, _, den = out.partition("/")
        return float(num) / float(den) if den else float(num)
    except Exception:
        return 30.0


def shortform_target_fps(video: Path) -> str:
    return "30" if source_fps(video) >= 29.5 else "24"


def snap_ranges_to_frames(edl: dict[str, Any], fps: int) -> int:
    changed = 0
    for r in edl.get("ranges", []):
        start = round(math.floor(round(float(r["start"]) * fps, 4)) / fps, 6)
        end = round(math.ceil(round(float(r["end"]) * fps, 4)) / fps, 6)
        if abs(start - float(r["start"])) > 1e-6 or abs(end - float(r["end"])) > 1e-6:
            r["start"], r["end"] = start, end
            changed += 1
    return changed


def trailing_silence(source: Path, start: float, end: float, noise_db: int = -35) -> float:
    dur = max(0.05, end - start)
    r = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-nostats", "-ss", f"{start:.6f}", "-t", f"{dur:.6f}",
            "-i", str(source), "-vn", "-af", f"silencedetect=noise={noise_db}dB:d=0.02", "-f", "null", "-",
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    starts: list[float] = []
    ends: list[float] = []
    for line in (r.stderr or "").splitlines():
        if "silence_start:" in line:
            try:
                starts.append(float(line.rsplit("silence_start:", 1)[1].split()[0]))
            except (ValueError, IndexError):
                pass
        elif "silence_end:" in line:
            try:
                ends.append(float(line.rsplit("silence_end:", 1)[1].split()[0]))
            except (ValueError, IndexError):
                pass
    if not starts:
        return 0.0
    last = starts[-1]
    if any(e > last + 1e-6 and e < dur - 0.02 for e in ends):
        return 0.0
    return max(0.0, dur - last)


def extract_segment(
    source: Path,
    seg_start: float,
    duration: float,
    grade_filter: str,
    out_path: Path,
    *,
    preview: bool = False,
    draft: bool = False,
    keep_resolution: bool = False,
    target_fps: int = 30,
    gain_db: float = 0.0,
    streams: str = "av",
) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    portrait = is_portrait_source(source)
    if draft:
        scale = "scale=-2:1280" if portrait else "scale=1280:-2"
    elif keep_resolution:
        scale = ""
    else:
        scale = "scale=-2:1920" if portrait else "scale=1920:-2"

    vf_parts: list[str] = []
    if is_hdr_source(source):
        vf_parts.append(hdr_chain(source))
    else:
        wide = wide_gamut_chain(source)
        if wide:
            vf_parts.append(wide)
    if scale:
        vf_parts.append(scale)
    if grade_filter:
        vf_parts.append("format=yuv420p")
        vf_parts.append(grade_filter)
    vf = ",".join(vf_parts)

    af_parts: list[str] = []
    if abs(gain_db) > 0.05:
        af_parts.append(f"volume={gain_db:+.2f}dB")
        if gain_db > 0:
            af_parts.append("alimiter=level_in=1:level_out=1:limit=0.95")
    fade_out_start = max(0.0, duration - 0.03)
    af_parts.append("afade=t=in:st=0:d=0.03")
    af_parts.append(f"afade=t=out:st={fade_out_start:.3f}:d=0.03")
    af = ",".join(af_parts)

    preset, crf = ("ultrafast", "28") if draft else (("fast", "22") if preview else ("fast", "18"))
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{seg_start:.6f}", "-i", str(source), "-t", f"{duration:.6f}"]
    if streams != "a":
        if vf:
            cmd += ["-vf", vf]
        cmd += ["-c:v", "libx264", "-preset", preset, "-crf", crf, "-pix_fmt", "yuv420p"]
        cmd += ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
        if not keep_resolution:
            cmd += ["-r", str(target_fps)]
        n_frames = max(1, round(duration * (source_fps(source) if keep_resolution else target_fps)))
        cmd += ["-frames:v", str(n_frames)]
    else:
        cmd += ["-vn"]

    if streams != "v":
        cmd += ["-af", af]
        if out_path.suffix.lower() == ".wav":
            cmd += ["-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2"]
        else:
            cmd += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    else:
        cmd += ["-an"]

    if out_path.suffix.lower() in (".mp4", ".mov"):
        cmd += ["-movflags", "+faststart"]
    cmd += [str(out_path)]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def jcut_settings(edl: dict[str, Any], fps: int) -> dict[str, Any] | None:
    cfg = edl.get("jcut", True)
    if cfg is False or cfg in {"off", "none"} or len(edl.get("ranges", [])) < 2:
        return None
    if not isinstance(cfg, dict):
        cfg = {}
    return {
        "lead_frames": max(0, int(cfg.get("lead_frames", JCUT_LEAD_FRAMES))),
        "tail_trim_frames": max(0, int(cfg.get("tail_trim_frames", JCUT_TAIL_TRIM_FRAMES))),
        "fps": fps,
    }


def plan_jcut(edl: dict[str, Any], edit_dir: Path, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    fps = cfg["fps"]
    lead = cfg["lead_frames"] / fps
    ranges = edl["ranges"]
    sources = edl["sources"]
    n = len(ranges)

    plan: list[dict[str, Any]] = []
    a_off = v_off = 0.0
    for i, r in enumerate(ranges):
        src = resolve_path(sources[r["source"]], edit_dir)
        start, end = float(r["start"]), float(r["end"])
        tail = 0.0
        avail = trailing_silence(src, start, end) if i < n - 1 else None
        if avail is not None and cfg["tail_trim_frames"]:
            budget = max(0.0, avail - 0.010)
            usable_frames = min(cfg["tail_trim_frames"], int(budget * fps))
            tail = usable_frames / fps

        a_in, a_out = start, end - tail
        # Evita cortar acima de metade do take em trechos curtos
        eff_lead = min(lead, max(0.0, (a_out - a_in) * 0.25)) if i > 0 else 0.0
        v_in = start + eff_lead
        v_out = a_out
        plan.append({
            "i": i, "src": src, "range": r,
            "a_in": a_in, "a_out": a_out, "a_off": a_off,
            "v_in": v_in, "v_out": v_out, "v_off": v_off,
            "tail_frames": round(tail * fps),
            "silence_avail_ms": round(avail * 1000) if avail is not None else None,
        })
        v_off += v_out - v_in
        a_off += (a_out - a_in) - eff_lead
    return plan


def assemble_jcut(plan: list[dict[str, Any]], out_path: Path, edit_dir: Path) -> None:
    work = plan[0]["video_path"].parent
    vlist = edit_dir / "_concat_jcut.txt"
    vlist.write_text("".join(f"file '{p['video_path'].resolve().as_posix()}'\n" for p in plan), encoding="utf-8")

    video_only = work / "_jcut_video.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(vlist), "-c", "copy", str(video_only)],
        check=True,
    )
    vlist.unlink(missing_ok=True)

    inputs: list[str] = []
    labels = ""
    refs = ""
    for k, p in enumerate(plan):
        inputs += ["-i", str(p["audio_path"])]
        smp = max(0, int(round(p["a_off"] * 48000)))
        labels += f"[{k}:a]adelay={smp}S|{smp}S[d{k}];"
        refs += f"[d{k}]"

    audio_only = work / "_jcut_audio.wav"
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *inputs, "-filter_complex",
            f"{labels}{refs}amix=inputs={len(plan)}:normalize=0:duration=longest,alimiter=limit=0.95[a]",
            "-map", "[a]", "-c:a", "pcm_s16le", str(audio_only),
        ],
        check=True,
    )

    total = sum(p["v_out"] - p["v_in"] for p in plan)
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(video_only), "-i", str(audio_only),
            "-map", "0:v", "-map", "1:a", "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-t", f"{total:.6f}", "-movflags", "+faststart", str(out_path),
        ],
        check=True,
    )
    video_only.unlink(missing_ok=True)
    audio_only.unlink(missing_ok=True)


def extract_and_assemble_jcut(
    edl: dict[str, Any],
    edit_dir: Path,
    cfg: dict[str, Any],
    *,
    preview: bool = False,
    draft: bool = False,
    keep_resolution: bool = False,
    jobs: int = 0,
    out_path: Path,
) -> list[dict[str, Any]]:
    resolved = resolve_grade_filter(edl.get("grade"))
    is_auto = resolved == "__AUTO__"
    clips_dir = edit_dir / ("clips_draft" if draft else ("clips_preview" if preview else "clips_graded"))
    clips_dir.mkdir(parents=True, exist_ok=True)
    for stale in list(clips_dir.glob("seg_*.mp4")) + list(clips_dir.glob("seg_*.wav")):
        stale.unlink(missing_ok=True)

    plan = plan_jcut(edl, edit_dir, cfg)
    if jobs <= 0:
        jobs = max(1, min(4, (os.cpu_count() or 4) // 3))

    def work(p: dict[str, Any]) -> dict[str, Any]:
        i, r = p["i"], p["range"]
        seg_filter = (
            auto_grade_for_clip(p["src"], start=p["v_in"], duration=max(0.1, p["v_out"] - p["v_in"]))[0]
            if is_auto else resolved
        )
        gain_db = float(r.get("gain_db", 0.0) or 0.0)
        vpath = clips_dir / f"seg_{i:02d}_{r['source']}_v.mp4"
        apath = clips_dir / f"seg_{i:02d}_{r['source']}_a.wav"
        extract_segment(
            p["src"], p["v_in"], p["v_out"] - p["v_in"], seg_filter, vpath,
            preview=preview, draft=draft, keep_resolution=keep_resolution, target_fps=cfg["fps"], streams="v",
        )
        extract_segment(
            p["src"], p["a_in"], p["a_out"] - p["a_in"], "", apath,
            preview=preview, draft=draft, keep_resolution=keep_resolution, target_fps=cfg["fps"], gain_db=gain_db, streams="a",
        )
        p["video_path"], p["audio_path"] = vpath, apath
        return p

    if jobs == 1 or len(plan) == 1:
        plan = [work(p) for p in plan]
    else:
        with ThreadPoolExecutor(max_workers=jobs) as ex:
            plan = list(ex.map(work, plan))

    assemble_jcut(plan, out_path, edit_dir)
    return plan


def measure_loudness(video_path: Path) -> dict[str, str] | None:
    proc = subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-nostats", "-i", str(video_path),
            "-af", f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}:print_format=json",
            "-vn", "-f", "null", "-",
        ],
        capture_output=True, text=True,
    )
    stderr = proc.stderr or ""
    start, end = stderr.rfind("{"), stderr.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(stderr[start : end + 1])
    except json.JSONDecodeError:
        return None
    needed = {"input_i", "input_tp", "input_lra", "input_thresh", "target_offset"}
    return data if needed.issubset(data.keys()) else None


def apply_voice_master(input_path: Path, output_path: Path) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-nostats", "-i", str(input_path),
            "-c:v", "copy", "-af", VOICE_MASTER_CHAIN,
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(output_path),
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )


def apply_loudnorm_two_pass(input_path: Path, output_path: Path, preview: bool = False) -> bool:
    if preview:
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-nostats", "-i", str(input_path),
                "-c:v", "copy", "-af", f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest", "-movflags", "+faststart", str(output_path),
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        return True
    m = measure_loudness(input_path)
    if m is None:
        return apply_loudnorm_two_pass(input_path, output_path, preview=True)
    flt = (
        f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}"
        f":measured_I={m['input_i']}:measured_TP={m['input_tp']}"
        f":measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}"
        f":offset={m['target_offset']}:linear=true"
    )
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-nostats", "-i", str(input_path),
            "-c:v", "copy", "-af", flt, "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-shortest", "-movflags", "+faststart", str(output_path),
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    return True


def build_segments_json(edl: dict[str, Any], out_path: Path | None = None) -> dict[str, Any]:
    jt = edl.get("jcut_timeline") or []
    segs: list[dict[str, Any]] = []
    if jt:
        for row in jt:
            segs.append({
                "beat": row.get("beat", ""),
                "source": row.get("source", "main"),
                "start": float(row["video_start_in_output"]),
                "dur": float(row["video_duration"]),
            })
    else:
        cursor = 0.0
        for r in edl.get("ranges", []):
            dur = round(float(r["end"]) - float(r["start"]), 6)
            segs.append({"beat": r.get("beat", ""), "source": r.get("source", "main"), "start": round(cursor, 6), "dur": dur})
            cursor += dur
    payload = {"segments": segs}
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def render_edl(
    edl_path: Path | str,
    out_path: Path | str,
    *,
    preview: bool = False,
    draft: bool = False,
    no_loudnorm: bool = False,
    voice_master: bool = False,
    keep_resolution: bool = False,
    no_jcut: bool = False,
    jcut_lead: int | None = None,
    jcut_tail_trim: int | None = None,
    jobs: int = 0,
) -> dict[str, Any]:
    edl_p = Path(edl_path).resolve()
    out_p = Path(out_path).resolve()
    edit_dir = edl_p.parent
    edl = json.loads(edl_p.read_text(encoding="utf-8-sig"))
    if not edl.get("ranges"):
        raise ValueError("EDL vazia (ranges ausente).")

    first_src = next(iter(edl.get("sources", {}).values()), None)
    target_fps = 30
    if first_src and not keep_resolution:
        src_p = resolve_path(first_src, edit_dir)
        target_fps = int(shortform_target_fps(src_p)) if src_p.is_file() else 30

    snap_ranges_to_frames(edl, target_fps)
    base_name = "base_draft.mp4" if draft else ("base_preview.mp4" if preview else "base.mp4")
    base_path = edit_dir / base_name

    jcut = None if no_jcut else jcut_settings(edl, target_fps)
    if jcut:
        if jcut_lead is not None:
            jcut["lead_frames"] = max(0, jcut_lead)
        if jcut_tail_trim is not None:
            jcut["tail_trim_frames"] = max(0, jcut_tail_trim)

    if jcut:
        plan = extract_and_assemble_jcut(
            edl, edit_dir, jcut, preview=preview, draft=draft,
            keep_resolution=keep_resolution, jobs=jobs, out_path=base_path,
        )
        edl["jcut_timeline"] = [
            {
                "beat": p["range"].get("beat"),
                "source": p["range"]["source"],
                "video_start_in_output": round(p["v_off"], 6),
                "video_duration": round(p["v_out"] - p["v_in"], 6),
                "audio_start_in_output": round(p["a_off"], 6),
                "audio_duration": round(p["a_out"] - p["a_in"], 6),
                "tail_trim_frames": p["tail_frames"],
            }
            for p in plan
        ]
        edl["total_duration_s"] = round(sum(p["v_out"] - p["v_in"] for p in plan), 3)
    else:
        clips_dir = edit_dir / ("clips_draft" if draft else ("clips_preview" if preview else "clips_graded"))
        clips_dir.mkdir(parents=True, exist_ok=True)
        for stale in list(clips_dir.glob("seg_*.mp4")) + list(clips_dir.glob("seg_*.wav")):
            stale.unlink(missing_ok=True)
        resolved = resolve_grade_filter(edl.get("grade"))
        is_auto = resolved == "__AUTO__"
        seg_paths: list[Path] = []
        for idx, r in enumerate(edl["ranges"]):
            src_p = resolve_path(edl["sources"][r["source"]], edit_dir)
            s0, s1 = float(r["start"]), float(r["end"])
            seg_flt = auto_grade_for_clip(src_p, start=s0, duration=max(0.1, s1 - s0))[0] if is_auto else resolved
            gain_db = float(r.get("gain_db", 0.0) or 0.0)
            seg_out = clips_dir / f"seg_{idx:02d}_{r['source']}.mp4"
            extract_segment(
                src_p, s0, s1 - s0, seg_flt, seg_out,
                preview=preview, draft=draft, keep_resolution=keep_resolution, target_fps=target_fps, gain_db=gain_db,
            )
            seg_paths.append(seg_out)
        if len(seg_paths) == 1:
            shutil.copy2(seg_paths[0], base_path)
        else:
            clist = edit_dir / "_concat.txt"
            clist.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in seg_paths), encoding="utf-8")
            subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(clist), "-c", "copy", "-movflags", "+faststart", str(base_path)], check=True)
            clist.unlink(missing_ok=True)
        edl.pop("jcut_timeline", None)
        edl["total_duration_s"] = round(sum(float(r["end"]) - float(r["start"]) for r in edl["ranges"]), 3)

    edl_p.write_text(json.dumps(edl, ensure_ascii=False, indent=2), encoding="utf-8")

    use_vm = voice_master or bool(edl.get("voice_master"))
    out_p.parent.mkdir(parents=True, exist_ok=True)
    if no_loudnorm and not use_vm:
        shutil.copy2(base_path, out_p)
    else:
        cur = base_path
        temps: list[Path] = []
        if use_vm:
            voiced = out_p.with_suffix(".voiced.mp4")
            apply_voice_master(cur, voiced)
            cur = voiced
            temps.append(voiced)
        if no_loudnorm:
            shutil.copy2(cur, out_p)
        else:
            apply_loudnorm_two_pass(cur, out_p, preview=(preview or draft))
        for tmp_f in temps:
            tmp_f.unlink(missing_ok=True)

    segs_json = build_segments_json(edl, edit_dir / "segments.json")
    return {
        "status": "executed",
        "output": str(out_p),
        "fps": target_fps,
        "duration_s": edl["total_duration_s"],
        "jcut_active": bool(jcut),
        "segments": segs_json["segments"],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Renderiza um corte multi-take com fades, grade e J-cut.")
    ap.add_argument("edl", type=Path)
    ap.add_argument("-o", "--output", type=Path, required=True)
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--draft", action="store_true")
    ap.add_argument("--no-loudnorm", action="store_true")
    ap.add_argument("--voice-master", action="store_true")
    ap.add_argument("--keep-resolution", action="store_true")
    ap.add_argument("--no-jcut", action="store_true")
    ap.add_argument("--jcut-lead", type=int, default=None)
    ap.add_argument("--jcut-tail-trim", type=int, default=None)
    ap.add_argument("--jobs", type=int, default=0)
    args = ap.parse_args(argv)
    res = render_edl(
        args.edl, args.output, preview=args.preview, draft=args.draft,
        no_loudnorm=args.no_loudnorm, voice_master=args.voice_master,
        keep_resolution=args.keep_resolution, no_jcut=args.no_jcut,
        jcut_lead=args.jcut_lead, jcut_tail_trim=args.jcut_tail_trim, jobs=args.jobs,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
