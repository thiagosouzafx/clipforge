"""Pipeline Longform 16:9 (YouTube/tutorial/vlog): capítulos, .srt CC e composição horizontal Remotion."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

from .nle_render import LOUDNORM_I, LOUDNORM_LRA, LOUDNORM_TP, render_edl
from .production import runtime_paths

SRT_ENDERS = ".!?…"


def _fmt_chapter(sec: float, long_hour: bool) -> str:
    s = int(round(sec))
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if long_hour or h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def generate_chapters_from_edl(edl_path: Path | str, out_path: Path | str) -> dict[str, Any]:
    """Gera bloco de capítulos YouTube a partir dos campos `chapter` em edl.json."""
    edl = json.loads(Path(edl_path).read_text(encoding="utf-8-sig"))
    ranges = edl.get("ranges") or []
    chapters: list[tuple[float, str]] = []
    t = 0.0
    for r in ranges:
        dur = float(r["end"]) - float(r["start"])
        title = (r.get("chapter") or "").strip()
        if title:
            chapters.append((t, title))
        t += max(0.0, dur)
    total = t
    if not chapters:
        raise ValueError('Nenhum capítulo marcado no EDL ("chapter": "Título").')
    if chapters[0][0] > 0.5:
        chapters.insert(0, (0.0, chapters[0][1]))
    chapters[0] = (0.0, chapters[0][1])

    long_hour = total >= 3600
    lines = [f"{_fmt_chapter(s, long_hour)} {title}" for s, title in chapters]
    content = "\n".join(lines) + "\n"
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(content, encoding="utf-8")

    warnings: list[str] = []
    if len(chapters) < 3:
        warnings.append(f"Apenas {len(chapters)} capítulos (YouTube recomenda >= 3).")
    for i, (s, title) in enumerate(chapters):
        nxt = chapters[i + 1][0] if i + 1 < len(chapters) else total
        if nxt - s < 10:
            warnings.append(f"Capítulo '{title}' tem {nxt - s:.0f}s (YouTube exige >= 10s).")

    return {
        "ok": True,
        "output": str(out),
        "count": len(chapters),
        "chapters": [{"start": s, "title": title} for s, title in chapters],
        "warnings": warnings,
        "text": content.rstrip(),
    }


def _load_words_for_srt(transcript_path: Path | None = None, captions_path: Path | None = None) -> list[dict[str, Any]]:
    if transcript_path:
        data = json.loads(Path(transcript_path).read_text(encoding="utf-8-sig"))
        words: list[dict[str, Any]] = []
        if data.get("segments"):
            for seg in data["segments"]:
                for w in seg.get("words") or []:
                    txt = (w.get("word") or w.get("text") or "").strip()
                    if not txt or w.get("cortar"):
                        continue
                    s = float(w.get("start", 0.0))
                    e = max(float(w.get("end", s)), s + 0.08)
                    words.append({"text": txt, "start": s, "end": e})
            if words:
                return words
        for w in data.get("words") or []:
            txt = (w.get("text") or w.get("word") or "").strip()
            if not txt or w.get("cortar") or w.get("start") is None:
                continue
            s = float(w["start"])
            e = max(float(w.get("end") or s), s + 0.08)
            words.append({"text": txt, "start": s, "end": e})
        return words

    if captions_path:
        rows = json.loads(Path(captions_path).read_text(encoding="utf-8-sig"))
        return [
            {"text": (c.get("text") or "").strip(), "start": c["startMs"] / 1000.0, "end": c["endMs"] / 1000.0}
            for c in rows if (c.get("text") or "").strip()
        ]
    return []


def _wrap_srt(text: str, max_chars: int, max_lines: int) -> str:
    words = text.split()
    if len(text) <= max_chars or max_lines <= 1:
        return text
    target = len(text) / 2.0
    best_i, best_d, run = 1, 1e9, 0
    for i in range(1, len(words)):
        run += len(words[i - 1]) + 1
        d = abs(run - target)
        if d < best_d:
            best_d, best_i = d, i
    return " ".join(words[:best_i]) + "\n" + " ".join(words[best_i:])


def _ts_srt(sec: float) -> str:
    ms = max(0, round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def generate_srt_from_transcript(
    *,
    transcript_path: Path | str | None = None,
    captions_path: Path | str | None = None,
    out_path: Path | str,
    max_chars: int = 42,
    max_lines: int = 2,
    max_dur: float = 6.0,
    min_dur: float = 1.0,
    gap: float = 0.7,
) -> dict[str, Any]:
    """Gera arquivo .srt padrão broadcast (YouTube CC) sem queimar legenda no vídeo."""
    words = _load_words_for_srt(
        Path(transcript_path) if transcript_path else None,
        Path(captions_path) if captions_path else None,
    )
    if not words:
        raise ValueError("Nenhuma palavra encontrada para gerar .srt.")

    cues: list[dict[str, Any]] = []
    cur: list[dict[str, Any]] = []
    cap = max_chars * max_lines

    def flush() -> None:
        if not cur:
            return
        s = cur[0]["start"]
        e = max(cur[-1]["end"], s + min_dur)
        cues.append({"start": s, "end": e, "text": " ".join(w["text"] for w in cur)})
        cur.clear()

    for i, w in enumerate(words):
        cur.append(w)
        cur_text = " ".join(x["text"] for x in cur)
        dur = w["end"] - cur[0]["start"]
        nxt = words[i + 1] if i + 1 < len(words) else None
        gap_next = (nxt["start"] - w["end"]) if nxt else 999.0
        if (
            w["text"][-1:] in SRT_ENDERS
            or len(cur_text) >= cap
            or (nxt and len(cur_text) + 1 + len(nxt["text"]) > cap)
            or dur >= max_dur
            or gap_next >= gap
        ):
            flush()
    flush()

    for i in range(len(cues) - 1):
        if cues[i]["end"] > cues[i + 1]["start"]:
            cues[i]["end"] = max(cues[i]["start"] + 0.4, cues[i + 1]["start"] - 0.02)

    blocks = [
        f"{idx + 1}\n{_ts_srt(c['start'])} --> {_ts_srt(c['end'])}\n{_wrap_srt(c['text'], max_chars, max_lines)}"
        for idx, c in enumerate(cues)
    ]
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")
    return {"ok": True, "output": str(out), "cues": len(cues)}


def _probe_video_spec(video_path: Path) -> dict[str, Any]:
    out = subprocess.check_output(
        [
            "ffprobe", "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", str(video_path),
        ],
        text=True,
    )
    data = json.loads(out or "{}")
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    fps_str = v.get("r_frame_rate") or "30/1"
    if "/" in fps_str:
        num, den = fps_str.split("/", 1)
        fps = round(float(num) / max(1.0, float(den)), 3)
    else:
        fps = float(fps_str)
    return {
        "width": int(v.get("width") or 1920),
        "height": int(v.get("height") or 1080),
        "fps": fps,
        "durationSec": round(float(data.get("format", {}).get("duration") or 15.0), 3),
    }


def render_longform_mp4(
    job_dir: Path | str,
    edl_path: Path | str,
    output_mp4: Path | str,
    *,
    edit_data: dict[str, Any] | None = None,
    workspace: Path | str = ".",
) -> dict[str, Any]:
    """Renderiza pipeline completo Longform 16:9: cut NLE -> capítulos -> ClipForge-Longform-16x9 -> re-mux loudnorm."""
    job = Path(job_dir).resolve()
    ws = Path(workspace).resolve()
    edl_file = Path(edl_path).resolve()
    long_dir = job / "longform"
    long_dir.mkdir(parents=True, exist_ok=True)

    cut_mp4 = long_dir / "cut.mp4"
    render_edl(edl_file, cut_mp4, preview=False, keep_resolution=True, jobs=2)
    spec = _probe_video_spec(cut_mp4)

    edl_obj = json.loads(edl_file.read_text(encoding="utf-8-sig"))
    chapters_info: dict[str, Any] | None = None
    if any((r.get("chapter") or "").strip() for r in edl_obj.get("ranges") or []):
        chapters_info = generate_chapters_from_edl(edl_file, long_dir / "chapters.txt")

    payload_edit = dict(edit_data or {})
    if "chapters" not in payload_edit and chapters_info:
        payload_edit["chapters"] = [{"title": c["title"], "start": c["start"], "dur": 2.4} for c in chapters_info["chapters"]]

    pub_dir = ws / "public"
    pub_cut = pub_dir / "longform" / job.name / "cut.mp4"
    pub_cut.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(cut_mp4, pub_cut)

    # Copia eventuais mídias locais de broll/soundtrack para public/
    staged_edit = json.loads(json.dumps(payload_edit))
    for item in staged_edit.get("broll") or []:
        src = str(item.get("src") or "").strip()
        if src and not src.startswith(("http://", "https://")):
            cand = Path(src) if Path(src).is_absolute() else (job / src)
            if cand.is_file():
                dst = pub_dir / "longform" / job.name / cand.name
                shutil.copy2(cand, dst)
                item["src"] = f"longform/{job.name}/{cand.name}"
    st_cfg = staged_edit.get("soundtrack")
    if isinstance(st_cfg, dict) and st_cfg.get("file"):
        cand = Path(st_cfg["file"]) if Path(st_cfg["file"]).is_absolute() else (job / st_cfg["file"])
        if cand.is_file():
            dst = pub_dir / "longform" / job.name / cand.name
            shutil.copy2(cand, dst)
            st_cfg["file"] = f"longform/{job.name}/{cand.name}"

    props = {
        "videoSrc": f"longform/{job.name}/cut.mp4",
        **spec,
        "editData": staged_edit,
    }
    node_bin, _, browser = runtime_paths(ws)
    raw_render = long_dir / "remotion_raw.mp4"
    out_final = Path(output_mp4).resolve()
    out_final.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        spec_file = Path(tmp) / "render_longform.json"
        spec_file.write_text(json.dumps({
            "entryPoint": str((ws / "remotion" / "index.ts").resolve()),
            "publicDir": str(pub_dir.resolve()),
            "browserExecutable": str(browser),
            "videos": [{
                "id": "ClipForge-Longform-16x9",
                "output": str(raw_render),
                "props": props,
            }],
        }), encoding="utf-8")
        proc = subprocess.run(
            [node_bin, str(ws / "remotion" / "scripts" / "render_batch.mjs"), "--spec", str(spec_file)],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[-600:])

    # Re-mux preservando o áudio original de cut.mp4 (sem drift) + loudnorm -14 LUFS
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-i", str(raw_render),
            "-i", str(cut_mp4),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy",
            "-af", f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            str(out_final),
        ],
        check=True,
        capture_output=True,
    )

    srt_info: dict[str, Any] | None = None
    tr_file = job / "transcript.json"
    if tr_file.is_file():
        try:
            srt_info = generate_srt_from_transcript(transcript_path=tr_file, out_path=long_dir / "captions.srt")
        except Exception:
            srt_info = None

    return {
        "ok": True,
        "output": str(out_final),
        "spec": spec,
        "chapters": chapters_info,
        "srt": srt_info,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Pipeline Longform 16:9 do ClipForge.")
    sub = ap.add_subparsers(dest="command", required=True)

    p_chap = sub.add_parser("chapters")
    p_chap.add_argument("edl", type=Path)
    p_chap.add_argument("-o", "--output", required=True, type=Path)

    p_srt = sub.add_parser("srt")
    p_srt.add_argument("--transcript", type=Path, default=None)
    p_srt.add_argument("--captions", type=Path, default=None)
    p_srt.add_argument("-o", "--output", required=True, type=Path)

    p_ren = sub.add_parser("render")
    p_ren.add_argument("--job-dir", required=True, type=Path)
    p_ren.add_argument("--edl", required=True, type=Path)
    p_ren.add_argument("-o", "--output", required=True, type=Path)
    p_ren.add_argument("--edit-data", type=Path, default=None)
    p_ren.add_argument("--workspace", type=Path, default=Path("."))

    args = ap.parse_args(argv)
    try:
        if args.command == "chapters":
            res = generate_chapters_from_edl(args.edl, args.output)
        elif args.command == "srt":
            res = generate_srt_from_transcript(
                transcript_path=args.transcript, captions_path=args.captions, out_path=args.output
            )
        else:
            ed = json.loads(args.edit_data.read_text(encoding="utf-8-sig")) if args.edit_data else None
            res = render_longform_mp4(args.job_dir, args.edl, args.output, edit_data=ed, workspace=args.workspace)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except Exception as err:
        print(json.dumps({"status": "failed", "error": str(err)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
