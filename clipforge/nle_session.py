"""Sessão NLE por corte do ClipForge Studio (edl.json, cut.mp4, waveform, thumbs, edit-data.json, state.json)."""

from __future__ import annotations

import array
import base64
import copy
import json
import sys
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any

from .jobpaths import work
from .caption_director import build_stacked_cues, export_shortform_caption_data, extract_output_words_from_clip
from .gatekeeper import Gatekeeper, calculate_approval_snapshot, editorial_digest
from .matting import generate_matting_for_clip, load_matting_overlays
from .nle_render import render_edl, shortform_target_fps
from .production import runtime_paths
from .runtime import read_json, write_json
from .scene_framing import framing_props
from .sfx import generate_sfx_stem
from .speech_regions import snap_range_to_speech, split_ranges_on_silences
from .track_points import generate_track_json
from .verify_cut import verify_cut
from .voice_levels import audit_ranges_levels

SHORTFORM_TO_CLIPFORGE_CAP = {
    "karaoke": "karaoke-rise",
    "stacked": "stacked",
    "scatter": "scatter",
    "simples": "widescreen-clean",
    "serifada": "editorial-spotlight",
    "classica": "widescreen-clean",
    "none": "widescreen-clean",
}
CLIPFORGE_TO_SHORTFORM_CAP = {
    "karaoke-rise": "karaoke",
    "stacked": "stacked",
    "scatter": "scatter",
    "widescreen-clean": "simples",
    "editorial-spotlight": "serifada",
    "active-pill": "karaoke",
}
SHORTFORM_TO_HOOK_MODEL = {
    "outline": "podcast",
    "card": "impacto",
    "realce": "editorial",
    "misto": "minimal",
    "none": "minimal",
}
HOOK_MODEL_TO_SHORTFORM = {
    "podcast": "outline",
    "impacto": "card",
    "editorial": "realce",
    "minimal": "misto",
}


def probe_duration(video_path: Path) -> float:
    """Devolve a duração em segundos via ffprobe, ou 0.0 se indisponível."""
    if not video_path.is_file() or video_path.stat().st_size < 1024:
        return 0.0
    try:
        res = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
            capture_output=True, text=True, check=False,
        )
        return round(float((res.stdout or "").strip()), 3)
    except (ValueError, OSError):
        return 0.0


def gen_waveform(video_path: Path, out_json: Path, bins_per_sec: int = 100) -> Path:
    """Extrai envelopes min/max (drawWave NLE) e picos normalizados a partir de PCM mono 8kHz."""
    rate = 8000
    step = max(1, rate // bins_per_sec)
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video_path), "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"],
        capture_output=True, check=True,
    )
    samples = array.array("h")
    samples.frombytes(proc.stdout[: len(proc.stdout) - (len(proc.stdout) % 2)])
    max_arr: list[int] = []
    min_arr: list[int] = []
    peaks: list[float] = []
    for i in range(0, len(samples), step):
        chunk = samples[i : i + step]
        hi = max((v for v in chunk), default=0)
        lo = min((v for v in chunk), default=0)
        max_arr.append(min(100, round(max(0, hi) * 100.0 / 32768.0)))
        min_arr.append(max(-100, round(min(0, lo) * 100.0 / 32768.0)))
        peaks.append(round(min(1.0, max(abs(hi), abs(lo)) / 32768.0), 4))
    dur = probe_duration(video_path) or round(len(samples) / rate, 3)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps({
        "peaksPerSec": bins_per_sec,
        "max": max_arr,
        "min": min_arr,
        "peaks": peaks,
        "binsPerSec": bins_per_sec,
        "duration": dur,
        "mtime": video_path.stat().st_mtime,
    }), encoding="utf-8")
    return out_json


def gen_thumbs(video_path: Path, out_dir: Path, every: float = 2.0, height: int = 72) -> Path:
    """Extrai filmstrip JPEG (%04d.jpg) e manifest.json para a timeline NLE."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.jpg"):
        old.unlink(missing_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y", "-i", str(video_path),
            "-vf", f"fps=1/{every},scale=-2:{height}",
            "-q:v", "6", str(out_dir / "%04d.jpg"),
        ],
        check=True,
    )
    count = len(list(out_dir.glob("*.jpg")))
    manifest = out_dir / "manifest.json"
    manifest.write_text(json.dumps({
        "count": count,
        "every": every,
        "mtime": video_path.stat().st_mtime,
    }), encoding="utf-8")
    return manifest


def load_transcript(job: Path, cid: str | None = None) -> dict[str, Any]:
    """transcript.json com as correções de palavra feitas no painel para o corte (meta "word_fixes").

    A correção fica no corte (entra no desfazer e não mexe no transcript.json, que é a base do job)."""
    f = job / "transcript.json"
    tr = read_json(f) if f.is_file() else {"segments": []}
    if not cid:
        return tr
    meta_file = work(job, "preview") / cid / "edit-meta.json"
    fixes = (read_json(meta_file).get("word_fixes") or {}) if meta_file.is_file() else {}
    if not fixes:
        return tr
    for seg in tr.get("segments", []):
        words = seg.get("words") or []
        hit = False
        for wi, w in enumerate(words):
            text = fixes.get(f"{seg.get('id', -1)}:{wi}")
            if text is not None:
                w["word"] = text
                hit = True
        if hit:
            seg["text"] = " ".join(str(w["word"]).strip() for w in words)
    return tr


def style_from_presentation(clip: dict[str, Any]) -> dict[str, Any]:
    """Deriva configuração da aba Estilo do ClipForge Studio a partir da presentation."""
    pres = clip.get("presentation") or {}
    saved = pres.get("shortformStyle") or {}
    cap_preset = pres.get("captionPreset", "widescreen-clean")
    hook_model = (pres.get("openingHook") or {}).get("model", "podcast")
    default_elements = {
        "tracking": bool(pres.get("scenes") or pres.get("staticCameraX") is not None),
        "dualCam": True,  # duas câmeras no plano aberto (topo em quem fala, base 16:9): padrão ligado
        "zoomAuto": True,
        "zoomCuts": True,
        "flashCut": False,  # sem transição por padrão: liga no painel (Inspector) ou escolhe por emenda
        "musicAI": False,
    }
    return {
        "edit": saved.get("edit", "limpa"),
        "headline": saved.get("headline", HOOK_MODEL_TO_SHORTFORM.get(hook_model, "outline")),
        "captions": saved.get("captions", CLIPFORGE_TO_SHORTFORM_CAP.get(cap_preset, "simples")),
        "accent": saved.get("accent", "#ff7713"),
        "elements": {**default_elements, **(saved.get("elements") or {})},
        "note": saved.get("note", ""),
    }


def _output_frame_to_sec(frame: int, fps: int = 30) -> float:
    return round(max(0.0, frame / max(1, fps)), 3)


def _soundtrack_prop(pres: dict[str, Any]) -> dict[str, Any] | None:
    from .soundtracks import edit_prop

    return edit_prop(pres)


def build_shortform_edit_data(
    clip: dict[str, Any],
    edl: dict[str, Any],
    words: list[dict[str, Any]],
    style: dict[str, Any],
    *,
    fps: int = 30,
) -> dict[str, Any]:
    """Constrói edit-data.json compatível tanto com a timeline/prévia 9:16 NLE quanto com ShortformComposition."""
    pres = clip.get("presentation") or {}
    hook = pres.get("openingHook") or {}
    text_style = pres.get("textStyle") or {}
    hook_lines = [str(x).strip() for x in (hook.get("lines") or []) if str(x).strip()]
    hook_text = " ".join(hook_lines) if hook_lines else str(clip.get("title") or "").strip()
    total_dur = float(edl.get("total_duration_s") or clip.get("duration_seconds") or 10.0)
    hook_end = round(min(total_dur, 4.2), 3)

    jt = edl.get("jcut_timeline") or []
    zoom_cuts: list[dict[str, Any]] = []
    zcfg = dict(pres.get("zoom") or {})
    zmode = zcfg.get("mode") or ("cuts" if (style.get("elements") or {}).get("zoomCuts", True) else "off")
    anchor = zcfg.get("anchor") or "face"
    curve = zcfg.get("curve") or "suave"
    inten = zcfg.get("intensity")

    effect = zcfg.get("effect") or "fixo"

    def _look(item: dict[str, Any], scale: float) -> dict[str, Any]:
        a = item.get("anchor") or anchor
        out = {"scale": round(scale, 4), "anchor": a, "curve": curve, "effect": item.get("effect") or effect}
        for k in ("inMs", "easing"):
            v = item.get(k, zcfg.get(k))
            if v is not None:
                out[k] = v
        if a == "free":
            out["x"] = float(item.get("x", zcfg.get("x", 50)))
            out["y"] = float(item.get("y", zcfg.get("y", 40)))
        return out

    # "cuts" (antigo "todas as emendas") = trechos marcados + intercalar nas emendas.
    alternate = zmode != "off" and (bool(zcfg.get("alternate")) or zmode == "cuts")
    if zmode != "off":
        ranges = edl.get("ranges") or []
        for seg in pres.get("zoomSegments") or []:
            a, b = float(seg["sourceStart"]), float(seg["sourceEnd"])
            cur, o0, o1 = 0.0, None, None
            for r in ranges:
                rs, re_ = float(r["start"]), float(r["end"])
                lo, hi = max(a, rs), min(b, re_)
                if hi > lo:
                    o0 = cur + lo - rs if o0 is None else o0
                    o1 = cur + hi - rs
                cur += re_ - rs
            if o0 is not None and o1 - o0 >= 0.3:
                sc = 1 + float(seg.get("intensity", inten if inten is not None else 25)) / 100
                zoom_cuts.append({"start": round(o0, 3), "end": round(o1, 3), "hold": True, **_look(seg, sc)})
    if alternate and len(jt) > 1:
        # Intercala a cada emenda (pausa ou palavra removida): um trecho com ênfase, o seguinte normal, e assim por
        # diante. A mudança de enquadramento disfarça o pulo da emenda. Trecho curto demais não alterna (não pisca).
        # Os trechos marcados com Z vêm antes na lista e têm prioridade.
        sc = 1 + float(inten if inten is not None else 25) / 100
        cuts = [float(row.get("video_start_in_output", 0.0)) for row in jt[1:]]
        # Com J/L-cut a IMAGEM troca `d` depois (J) ou antes (L) do áudio. A troca de zoom precisa cair no mesmo
        # quadro da troca de imagem; no instante do áudio ela vira um segundo pulo ~300 ms antes do corte real.
        from .joins import joins_of, video_ranges

        a_ranges = edl.get("ranges") or []
        if len(a_ranges) == len(jt):
            v_ranges = video_ranges(a_ranges, joins_of(pres))
            cuts = [round(c + (v_ranges[k][0] - float(a_ranges[k]["start"])), 4)
                    for k, c in enumerate(cuts, start=1)]
        bounds = cuts + [total_dur]
        on = False
        for i, c in enumerate(cuts):
            if bounds[i + 1] - c < 0.6:
                if on and zoom_cuts and zoom_cuts[-1].get("auto"):
                    zoom_cuts[-1]["end"] = round(bounds[i + 1], 3)
                continue
            on = not on
            if on:
                zoom_cuts.append({"start": round(c, 3), "end": round(bounds[i + 1], 3), "hold": True, "auto": True,
                                  **_look(zcfg, sc)})

    # Frases em destaque: trechos de fonte → segundos de saída (o trecho cortado no meio some da frase).
    phrases: list[dict[str, Any]] = []
    ranges_all = edl.get("ranges") or []
    for seg in pres.get("phraseSegments") or []:
        a, b = float(seg["sourceStart"]), float(seg["sourceEnd"])
        cur, o0, o1 = 0.0, None, None
        for r in ranges_all:
            rs, re_ = float(r["start"]), float(r["end"])
            lo, hi = max(a, rs), min(b, re_)
            if hi > lo:
                o0 = cur + lo - rs if o0 is None else o0
                o1 = cur + hi - rs
            cur += re_ - rs
        if o0 is not None and o1 - o0 >= 0.15:
            phrases.append({"start": round(o0, 3), "end": round(o1, 3)})

    word_accents: list[dict[str, Any]] = []
    behind: list[dict[str, Any]] = []
    for w in words:
        if w.get("emphasized") and len(word_accents) < 6:
            ws = round(w["startMs"] / 1000.0, 3)
            we = round(max(w["endMs"] / 1000.0, ws + 0.4), 3)
            word_accents.append({"ref": f"word-{len(word_accents)}", "text": w["text"], "start": ws, "end": we})

    edit_style = pres.get("editStyle") or {}
    cues = edit_style.get("cues") or []
    split_inserts: list[dict[str, Any]] = []
    for idx, cue in enumerate(cues):
        cs = _output_frame_to_sec(int(cue.get("startFrame", 0)), fps)
        ce = _output_frame_to_sec(int(cue.get("endFrame", 30)), fps)
        txt = str(cue.get("text") or "").strip()
        if ce <= cs:
            ce = round(cs + 1.5, 3)
        if cue.get("behindPerson") and txt:
            behind.append({"ref": f"behind-{idx}", "words": [txt[:18]], "start": cs, "dur": round(ce - cs, 3)})
        elif txt:
            split_inserts.append({"ref": f"cue-{idx}", "label": txt, "start": cs, "end": ce})

    edit_mode = style.get("edit", "limpa")
    split_prop = None
    if edit_mode in {"split", "split2"}:
        split_prop = {
            "enabled": True,
            "mode": edit_mode,
            "position": "top" if edit_mode == "split" else "bottom",
        }

    return {
        "style": style,
        "staticCameraX": pres.get("staticCameraX"),
        "scenes": framing_props(clip, warn=False).get("scenes"),
        "containSource": framing_props(clip, warn=False)["containSource"],
        "hook": {
            "text": hook_text,
            "lines": hook_lines,
            "label": hook.get("label", ""),
            "style": style.get("headline", "outline"),
            "accent": style.get("accent", "#ff7713"),
            "endSec": hook_end,
            "enabled": style.get("headline", "outline") != "none" and bool(hook_text),
            **({"accentLine": int(hook["accentLine"])} if "accentLine" in hook else {}),
            **({"look": text_style["hook"]} if isinstance(text_style.get("hook"), dict) else {}),
        },
        "captionStyle": style.get("captions", "simples"),
        "captionsEnabled": style.get("captions", "simples") != "none",
        "captionConfig": {
            "accent": style.get("accent", "#ff7713"),
            "fontSize": float(pres.get("subtitleFontSize") or 64),
            **({"look": text_style["captions"]} if isinstance(text_style.get("captions"), dict) else {}),
        },
        "soundtrack": _soundtrack_prop(pres),
        "elements": style.get("elements") or {},
        "split": split_prop,
        "zoomCuts": zoom_cuts,
        "inserts": [],
        "splitInserts": split_inserts,
        "splitVideos": [],
        "images": _image_windows(clip, edl.get("ranges") or []),
        "behind": behind,
        "wordAccents": word_accents,
        "phrases": phrases,
        **({"phraseLook": text_style["phrase"]} if isinstance(text_style.get("phrase"), dict) else {}),
        **({"coverLook": text_style["cover"]} if isinstance(text_style.get("cover"), dict) else {}),
        "cenas": [],
    }


def _image_windows(clip: dict[str, Any], ranges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from .transitions import image_windows

    return image_windows(clip, ranges)


def _resolve_clip_ranges(clip: dict[str, Any]) -> list[dict[str, Any]]:
    pres = clip.get("presentation") or {}
    intervals = pres.get("sourceIntervals")
    if isinstance(intervals, list) and intervals:
        return [
            {
                "source": "main",
                "start": float(it["sourceStart"]),
                "end": float(it["sourceEnd"]),
                "beat": it.get("speaker") or clip.get("title") or f"take {i + 1}",
            }
            for i, it in enumerate(intervals)
        ]
    return [{
        "source": "main",
        "start": float(clip["source_start_seconds"]),
        "end": float(clip["source_end_seconds"]),
        "beat": clip.get("title") or "take 1",
    }]


def prepare_nle_session(
    job_dir: Path | str,
    clip_id: str,
    *,
    snap: bool = True,
    auto_split: bool = False,
    min_pause: float = 0.45,
    preview: bool = True,
    render_video: bool = True,
    custom_ranges: list[dict[str, Any]] | None = None,
    invalidate_final: bool = False,
    jcut: bool = True,
) -> dict[str, Any]:
    """Gera/atualiza a sessão NLE em jobs/<job>/preview/<clip_id>/ com snap, J-cut, waveform e legendas."""
    job = Path(job_dir).resolve()
    plan_path = job / "edit-plan.json"
    plan = read_json(plan_path)
    clip = next((c for c in plan.get("clips", []) if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError(f"Corte '{clip_id}' não encontrado.")

    transcript = load_transcript(job, clip_id)
    src_rel = (plan.get("source") or {}).get("path", "")
    src_path = Path(src_rel)
    if not src_path.is_absolute():
        src_path = (job / src_rel).resolve()

    raw_ranges = custom_ranges or _resolve_clip_ranges(clip)
    has_real_src = src_path.is_file() and src_path.stat().st_size > 1024
    if auto_split and has_real_src:
        raw_ranges = split_ranges_on_silences(src_path, raw_ranges, min_pause=min_pause)
    snapped_ranges: list[dict[str, Any]] = []

    for r in raw_ranges:
        s0, s1 = float(r["start"]), float(r["end"])
        snap_meta: dict[str, Any] = {}
        if snap and has_real_src:
            try:
                sp = snap_range_to_speech(src_path, s0, s1)
                if sp["end"] - sp["start"] >= 0.4:
                    s0, s1 = sp["start"], sp["end"]
                    snap_meta = {"snapped": sp.get("snapped", False)}
            except Exception:
                pass
        entry: dict[str, Any] = {
            "source": r.get("source", "main"),
            "start": round(s0, 3),
            "end": round(max(s0 + 0.25, s1), 3),
            "beat": r.get("beat", clip.get("title", "take")),
        }
        if "gain_db" in r:
            entry["gain_db"] = float(r["gain_db"])
        if snap_meta:
            entry["snap_meta"] = snap_meta
        snapped_ranges.append(entry)

    level_audit: dict[str, Any] = {}
    if has_real_src and snapped_ranges:
        try:
            level_audit = audit_ranges_levels(src_path, snapped_ranges)
            for row, aud in zip(snapped_ranges, level_audit.get("ranges") or []):
                if aud.get("low") and "gain_db" not in row:
                    row["suggested_gain_db"] = min(6.0, float(aud.get("suggested_gain_db") or round(-aud["delta_db"] * 0.6, 1)))
        except Exception:
            level_audit = {}

    preview_dir = work(job, "preview") / clip_id
    preview_dir.mkdir(parents=True, exist_ok=True)
    fps = int(shortform_target_fps(src_path)) if has_real_src else 30

    edl_path = preview_dir / "edl.json"
    edl_data: dict[str, Any] = {
        "fps": fps,
        "sources": {"main": str(src_path)},
        "grade": "auto",
        "ranges": snapped_ranges,
        **({} if jcut else {"jcut": False}),
    }
    edl_path.write_text(json.dumps(edl_data, ensure_ascii=False, indent=2), encoding="utf-8")

    cut_path = preview_dir / "cut.mp4"
    qc_summary: dict[str, Any] | None = None
    if render_video and has_real_src:
        render_edl(edl_path, cut_path, preview=preview, jobs=2)
        gen_waveform(cut_path, preview_dir / "waveform.json")
        gen_thumbs(cut_path, preview_dir / "thumbs")
        qc_summary = verify_cut(edl_path, cut_path)
        edl_data = json.loads(edl_path.read_text(encoding="utf-8-sig"))
    else:
        edl_data["total_duration_s"] = round(sum(float(r["end"]) - float(r["start"]) for r in snapped_ranges), 3)
        edl_path.write_text(json.dumps(edl_data, ensure_ascii=False, indent=2), encoding="utf-8")

    pres = clip.get("presentation") or {}
    emphasis_words = pres.get("emphasisWords") or []
    export_shortform_caption_data(transcript, edl_data, preview_dir, emphasis_words=emphasis_words)

    words_projected = extract_output_words_from_clip(transcript, edl_data, emphasis_words=emphasis_words)
    style = style_from_presentation(clip)
    track_file = preview_dir / "track.json"
    if (style.get("elements") or {}).get("tracking") or track_file.is_file():
        track_src = cut_path if (cut_path.is_file() and cut_path.stat().st_size > 1024) else (src_path if has_real_src else None)
        if track_src is not None:
            try:
                t_s = 0.0 if track_src == cut_path else float(snapped_ranges[0]["start"])
                t_e = None if track_src == cut_path else float(snapped_ranges[-1]["end"])
                generate_track_json(track_src, track_file, start_sec=t_s, end_sec=t_e)
            except Exception:
                pass
    prev_edit_file = preview_dir / "edit-data.json"
    prev_edit_data = json.loads(prev_edit_file.read_text(encoding="utf-8-sig")) if prev_edit_file.is_file() else {}
    edit_data = _merge_manual_visuals(build_shortform_edit_data(clip, edl_data, words_projected, style, fps=fps), prev_edit_data)
    prev_edit_file.write_text(json.dumps(edit_data, ensure_ascii=False, indent=2), encoding="utf-8")

    has_style_chosen = bool(pres.get("shortformStyle"))
    final_rel = None
    if not invalidate_final:
        render_candidate = work(job, "renders-tecnico") / f"{clip_id}-shortform-vertical.mp4"
        if not render_candidate.is_file() and clip.get("render_path"):
            cand = Path(clip["render_path"])
            if not cand.is_absolute():
                cand = (job / cand).resolve()
            if cand.is_file():
                render_candidate = cand
        if render_candidate.is_file():
            final_rel = f"../final/{clip_id}.mp4"

    state_payload: dict[str, Any] = {
        "clipId": clip_id,
        "project": f"{plan.get('project_id', 'ClipForge Studio')} · {clip['title']}",
        "message": (
            f"v{clip['version']} · {len(snapped_ranges)} take(s)"
            + (" · snap + J-cut" if len(snapped_ranges) > 1 else " · snap acústico")
        ),
        "phase": 2 if (has_style_chosen or final_rel or bool(emphasis_words)) else 1,
        "awaitingStyle": not has_style_chosen,
        "fps": fps,
        "video": "cut.mp4" if cut_path.is_file() else None,
        "captions": "captions.json",
        "cues": "caption-cues.json",
        "editData": "edit-data.json",
        "finalVideo": final_rel,
        "staticCameraX": pres.get("staticCameraX"),
        "scenes": pres.get("scenes"),
        "sourceDurations": {"main": float((plan.get("source") or {}).get("duration_seconds") or 0.0)},
        "style": style,
        "verify": qc_summary,
        "levelAudit": level_audit,
    }
    (preview_dir / "state.json").write_text(json.dumps(state_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return state_payload


def apply_style_to_plan(
    job_dir: Path | str,
    clip_id: str,
    style_payload: dict[str, Any],
) -> dict[str, Any]:
    """Grava escolha da aba Estilo do NLE em edit-plan.json (presentation.shortformStyle + captionPreset/openingHook)."""
    job = Path(job_dir).resolve()
    plan_path = job / "edit-plan.json"
    plan = read_json(plan_path)
    clip = next((c for c in plan.get("clips", []) if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError(f"Corte '{clip_id}' não encontrado.")

    pres = dict(clip.get("presentation") or {})
    sf_style = {
        "edit": str(style_payload.get("edit") or "limpa"),
        "headline": str(style_payload.get("headline") or "outline"),
        "captions": str(style_payload.get("captions") or "karaoke"),
        "accent": str(style_payload.get("accent") or "#ff7713"),
        "elements": {str(k): bool(v) for k, v in (style_payload.get("elements") or {}).items()},
        "note": str(style_payload.get("note") or ""),
    }
    pres["shortformStyle"] = sf_style
    pres["captionPreset"] = SHORTFORM_TO_CLIPFORGE_CAP.get(sf_style["captions"], pres.get("captionPreset", "widescreen-clean"))
    hook = dict(pres.get("openingHook") or {"model": "podcast", "lines": [clip.get("title", "Corte")[:40]]})
    if sf_style["headline"] != "none":
        hook["model"] = SHORTFORM_TO_HOOK_MODEL.get(sf_style["headline"], hook.get("model", "podcast"))
        pres["openingHook"] = hook
    clip["presentation"] = pres
    clip["render_status"] = "not_started"
    clip["human_decision"] = "pending"
    clip.pop("render_path", None)
    clip.pop("preview_path", None)
    clip.pop("human_approval_version", None)
    clip.pop("approval_snapshot_sha256", None)
    if clip.get("editorial_sha256"):
        clip["editorial_sha256"] = editorial_digest(plan, clip)
    if clip.get("human_editorial_approval") and int(clip["human_editorial_approval"].get("version", -1)) == int(clip["version"]):
        clip["human_editorial_approval"]["editorial_sha256"] = editorial_digest(plan, clip)
    Gatekeeper().validator.validate(plan)
    write_json(plan_path, plan)

    preview_dir = work(job, "preview") / clip_id
    edl_path = preview_dir / "edl.json"
    transcript = load_transcript(job, clip_id)
    edl_data = json.loads(edl_path.read_text(encoding="utf-8-sig")) if edl_path.is_file() else {"ranges": _resolve_clip_ranges(clip)}
    words = extract_output_words_from_clip(transcript, edl_data, emphasis_words=pres.get("emphasisWords") or [])
    prev_edit_file = preview_dir / "edit-data.json"
    prev_edit_data = json.loads(prev_edit_file.read_text(encoding="utf-8-sig")) if prev_edit_file.is_file() else {}
    edit_data = _merge_manual_visuals(build_shortform_edit_data(clip, edl_data, words, sf_style, fps=int(edl_data.get("fps") or 30)), prev_edit_data)
    preview_dir.mkdir(parents=True, exist_ok=True)
    prev_edit_file.write_text(json.dumps(edit_data, ensure_ascii=False, indent=2), encoding="utf-8")

    track_file = preview_dir / "track.json"
    if (sf_style.get("elements") or {}).get("tracking") and not track_file.is_file():
        cut_file = preview_dir / "cut.mp4"
        src_rel = (plan.get("source") or {}).get("path", "")
        src_file = Path(src_rel) if Path(src_rel).is_absolute() else (job / src_rel).resolve()
        track_src = cut_file if (cut_file.is_file() and cut_file.stat().st_size > 1024) else (src_file if src_file.is_file() else None)
        if track_src is not None:
            try:
                t_s = 0.0 if track_src == cut_file else float(clip["source_start_seconds"])
                t_e = None if track_src == cut_file else float(clip["source_end_seconds"])
                generate_track_json(track_src, track_file, start_sec=t_s, end_sec=t_e)
            except Exception:
                pass

    state_path = preview_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8-sig")) if state_path.is_file() else {}
    state.update({
        "clipId": clip_id,
        "phase": 2,
        "awaitingStyle": False,
        "finalVideo": None,
        "finalStale": True,
        "style": sf_style,
        "staticCameraX": pres.get("staticCameraX"),
        "scenes": pres.get("scenes"),
        "editData": "edit-data.json",
        "captions": "captions.json",
        "cues": "caption-cues.json",
        "message": f"Estilo aplicado ({sf_style['edit']} · {sf_style['captions']}) — prévia ao vivo pronta",
    })
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    (preview_dir / "preview_style.json").write_text(json.dumps(style_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return state


def apply_nle_ranges_to_plan(
    job_dir: Path | str,
    clip_id: str,
    ranges: list[dict[str, Any]],
    *,
    snap: bool = True,
    notes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Aplica cortes/splits/trims da timeline NLE no edit-plan.json (sourceIntervals) e reconstrói cut.mp4."""
    job = Path(job_dir).resolve()
    plan_path = job / "edit-plan.json"
    plan = read_json(plan_path)
    clip = next((c for c in plan.get("clips", []) if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError(f"Corte '{clip_id}' não encontrado.")
    if not ranges:
        raise ValueError("Mantenha ao menos um intervalo ativo na timeline.")

    clean_ranges: list[dict[str, Any]] = []
    src_rel = (plan.get("source") or {}).get("path", "")
    src_path = Path(src_rel) if Path(src_rel).is_absolute() else (job / src_rel).resolve()
    has_real_src = src_path.is_file() and src_path.stat().st_size > 1024

    for idx, r in enumerate(ranges):
        s0, s1 = float(r["start"]), float(r["end"])
        if s1 <= s0:
            raise ValueError(f"Intervalo inválido no take {idx + 1}: {s0} -> {s1}")
        if snap and has_real_src:
            try:
                sp = snap_range_to_speech(src_path, s0, s1)
                if sp["end"] - sp["start"] >= 0.4:
                    s0, s1 = sp["start"], sp["end"]
            except Exception:
                pass
        clean_ranges.append({
            "source": str(r.get("source") or "main"),
            "start": round(s0, 3),
            "end": round(s1, 3),
            "beat": str(r.get("beat") or clip.get("title") or f"take {idx + 1}"),
            **({"gain_db": float(r["gain_db"])} if "gain_db" in r else {}),
        })

    new_start = min(r["start"] for r in clean_ranges)
    new_end = max(r["end"] for r in clean_ranges)
    total_dur = round(sum(r["end"] - r["start"] for r in clean_ranges), 3)

    pres = dict(clip.get("presentation") or {})
    old_intervals = pres.get("sourceIntervals") or [
        {"sourceStart": float(clip["source_start_seconds"]), "sourceEnd": float(clip["source_end_seconds"])}
    ]
    pres["sourceIntervals"] = [
        {
            "sourceStart": r["start"],
            "sourceEnd": r["end"],
            "jCutFrames": 5 if i > 0 else 0,
            **({"speaker": r["beat"][:64]} if r.get("beat") else {}),
        }
        for i, r in enumerate(clean_ranges)
    ]
    if pres.get("scenes"):
        # Planos em quadros de saída seguem o mesmo instante da fonte; sem como remapear, voltam ao automático.
        from .scene_framing import remap_scenes
        remapped = remap_scenes(pres["scenes"], old_intervals, pres["sourceIntervals"])
        if remapped:
            pres["scenes"] = remapped
        else:
            pres.pop("scenes", None)
    if pres.get("emphasisWords"):
        pres["emphasisWords"] = [
            ew for ew in pres["emphasisWords"]
            if any(r["start"] - 0.15 <= float(ew.get("sourceStart", -1)) <= r["end"] + 0.15 for r in clean_ranges)
        ]

    clip["version"] = int(clip.get("version", 1)) + 1
    clip["source_start_seconds"] = new_start
    clip["source_end_seconds"] = new_end
    clip["duration_seconds"] = total_dur
    clip["render_status"] = "not_started"
    clip["human_decision"] = "pending"
    clip["presentation"] = pres
    clip.pop("render_path", None)
    clip.pop("preview_path", None)
    clip.pop("human_approval_version", None)
    clip.pop("approval_snapshot_sha256", None)
    clip["editorial_sha256"] = editorial_digest(plan, clip)
    if clip.get("human_editorial_approval"):
        clip["human_editorial_approval"]["version"] = clip["version"]
        clip["human_editorial_approval"]["editorial_sha256"] = clip["editorial_sha256"]

    Gatekeeper().validator.validate(plan)
    write_json(plan_path, plan)

    state = prepare_nle_session(
        job,
        clip_id,
        snap=False,
        preview=True,
        render_video=has_real_src,
        custom_ranges=clean_ranges,
        invalidate_final=True,
    )
    (work(job, "preview") / clip_id / "preview_edits.json").unlink(missing_ok=True)
    return {
        "ok": True,
        "clip_id": clip_id,
        "version": clip["version"],
        "ranges": clean_ranges,
        "notes_count": len(notes or []),
        "state": state,
    }


def auto_split_clip_ranges(
    job_dir: Path | str,
    clip_id: str,
    *,
    min_pause: float = 0.45,
    apply_now: bool = True,
) -> dict[str, Any]:
    """Detecta pausas internas >= min_pause no trecho atual e divide em takes na timeline."""
    job = Path(job_dir).resolve()
    plan = read_json(job / "edit-plan.json")
    clip = next((c for c in plan.get("clips", []) if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError(f"Corte '{clip_id}' não encontrado.")
    src_rel = (plan.get("source") or {}).get("path", "")
    src_path = Path(src_rel) if Path(src_rel).is_absolute() else (job / src_rel).resolve()
    base_ranges = [{
        "source": "main",
        "start": float(clip["source_start_seconds"]),
        "end": float(clip["source_end_seconds"]),
        "beat": clip.get("title") or clip_id,
    }]
    if not (src_path.is_file() and src_path.stat().st_size > 1024):
        return {"ok": True, "clip_id": clip_id, "ranges": base_ranges, "split_count": 0}
    split_ranges = split_ranges_on_silences(src_path, base_ranges, min_pause=min_pause)
    if apply_now:
        res = apply_nle_ranges_to_plan(job, clip_id, split_ranges, snap=False)
        res["split_count"] = max(0, len(split_ranges) - 1)
        return res
    return {"ok": True, "clip_id": clip_id, "ranges": split_ranges, "split_count": max(0, len(split_ranges) - 1)}


def approve_clip_in_plan(
    job_dir: Path | str,
    clip_id: str,
    *,
    note: str = "Aprovado pelo usuário no ClipForge Studio.",
) -> dict[str, Any]:
    """Registra aprovação humana válida para o Gatekeeper em edit-plan.json."""
    job = Path(job_dir).resolve()
    plan_path = job / "edit-plan.json"
    plan = read_json(plan_path)
    clip = next((c for c in plan.get("clips", []) if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError(f"Corte '{clip_id}' não encontrado.")
    ver = int(clip["version"])
    clip["editorial_version"] = ver
    clip["editorial_sha256"] = editorial_digest(plan, clip)
    clip["human_editorial_approval"] = {
        "version": ver,
        "editorial_sha256": clip["editorial_sha256"],
        "notes": note,
    }
    clip["human_decision"] = "approved"
    clip["human_approval_version"] = ver
    clip["approval_snapshot_sha256"] = calculate_approval_snapshot(plan, clip)
    Gatekeeper().validator.validate(plan)
    write_json(plan_path, plan)

    state_file = work(job, "preview") / clip_id / "state.json"
    if state_file.is_file():
        st = json.loads(state_file.read_text(encoding="utf-8-sig"))
        st["humanDecision"] = "approved"
        st["approvedVersion"] = ver
        st["message"] = f"v{ver} · aprovado para render em lote"
        state_file.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")

    return {"ok": True, "clip_id": clip_id, "version": ver, "human_decision": "approved"}


def _merge_manual_visuals(new_edit: dict[str, Any], prev_edit: dict[str, Any]) -> dict[str, Any]:
    """Preserva inserts/behind/splitInserts adicionados manualmente no painel quando o estilo ou corte é recalculado."""
    if not isinstance(prev_edit, dict):
        return new_edit
    for key in ("inserts", "behind", "splitInserts", "splitVideos"):
        manual = [
            it for it in (prev_edit.get(key) or [])
            if isinstance(it, dict) and str(it.get("ref") or "").startswith("manual-")
        ]
        if manual:
            existing_refs = {str(x.get("ref") or "") for x in (new_edit.get(key) or [])}
            merged = list(new_edit.get(key) or [])
            for item in manual:
                if item.get("ref") not in existing_refs:
                    merged.append(item)
            new_edit[key] = merged
    if prev_edit.get("splitInserts") and not new_edit.get("split"):
        if any(str(x.get("ref") or "").startswith("manual-") for x in prev_edit["splitInserts"]):
            new_edit["split"] = {"enabled": True, "mode": "split", "position": "top"}
    # Trilha antiga (fora do painel) segue; a do painel (_trabalho/trilhas) vem só de presentation.soundtrack,
    # para o desfazer conseguir tirá-la.
    if new_edit.get("soundtrack") is None and isinstance(prev_edit.get("soundtrack"), dict) \
            and prev_edit["soundtrack"].get("enabled") \
            and not str(prev_edit["soundtrack"].get("file") or "").startswith("_trabalho/trilhas/"):
        new_edit["soundtrack"] = dict(prev_edit["soundtrack"])
    return new_edit


def _stage_media_src(
    job: Path,
    clip_id: str,
    src: str,
    *,
    public_dir: Path | None = None,
) -> str:
    """Resolve caminho de mídia visual (insert/behind/matte) e copia para public_dir quando necessário."""
    clean = str(src or "").strip()
    if not clean or clean.startswith(("http://", "https://", "data:", "blob:")):
        return clean
    rel = clean.lstrip("/")
    if rel.startswith("media/"):
        rel = rel[len("media/"):]
    if public_dir is None:
        return rel
    candidates = [
        job / rel,
        work(job, "preview") / clip_id / rel,
        Path(clean) if Path(clean).is_absolute() else (job / rel),
    ]
    found = next((c for c in candidates if c.is_file() and c.stat().st_size > 0), None)
    if found is None:
        return rel
    target_rel = rel if rel.startswith(("assets/", "mattes/", "sfx/", "proxies/")) else f"assets/{clip_id}/{found.name}"
    dst = public_dir / target_rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.is_file() or dst.stat().st_size != found.stat().st_size:
        shutil.copy2(found, dst)
    return target_rel


def _invalidate_clip_approval_and_final(
    plan: dict[str, Any],
    clip: dict[str, Any],
    job: Path,
    clip_id: str,
    edit_data: dict[str, Any],
    *,
    message: str,
) -> dict[str, Any]:
    clip["render_status"] = "not_started"
    clip["human_decision"] = "pending"
    clip.pop("render_path", None)
    clip.pop("preview_path", None)
    clip.pop("human_approval_version", None)
    clip.pop("approval_snapshot_sha256", None)
    if clip.get("editorial_sha256"):
        clip["editorial_sha256"] = editorial_digest(plan, clip)
    if clip.get("human_editorial_approval") and int(clip["human_editorial_approval"].get("version", -1)) == int(clip["version"]):
        clip["human_editorial_approval"]["editorial_sha256"] = editorial_digest(plan, clip)
    Gatekeeper().validator.validate(plan)
    write_json(job / "edit-plan.json", plan)

    preview_dir = work(job, "preview") / clip_id
    preview_dir.mkdir(parents=True, exist_ok=True)
    (preview_dir / "edit-data.json").write_text(json.dumps(edit_data, ensure_ascii=False, indent=2), encoding="utf-8")
    state_file = preview_dir / "state.json"
    st = json.loads(state_file.read_text(encoding="utf-8-sig")) if state_file.is_file() else {"clipId": clip_id}
    st.update({
        "phase": 2,
        "awaitingStyle": False,
        "finalVideo": None,
        "finalStale": True,
        "humanDecision": "pending",
        "editData": "edit-data.json",
        "message": message,
    })
    state_file.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    return st


def add_visual_asset_to_clip(
    job_dir: Path | str,
    clip_id: str,
    *,
    kind: str,
    start_sec: float,
    end_sec: float | None = None,
    dur_sec: float = 2.5,
    label: str = "",
    words: list[str] | None = None,
    src_path: str | None = None,
    filename: str | None = None,
    data_base64: str | None = None,
) -> dict[str, Any]:
    """Adiciona B-roll / Insert, Texto ou Imagem Atrás da Pessoa, ou Split Frame ao edit-data.json e prepara matting."""
    norm_kind = str(kind or "").strip().lower()
    if norm_kind not in {"insert", "behind_word", "behind_image", "split"}:
        raise ValueError(f"Tipo de ativo visual inválido: '{kind}'.")
    job = Path(job_dir).resolve()
    plan_path = job / "edit-plan.json"
    plan = read_json(plan_path)
    clip = next((c for c in plan.get("clips", []) if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError(f"Corte '{clip_id}' não encontrado.")

    preview_dir = work(job, "preview") / clip_id
    edl_file = preview_dir / "edl.json"
    edl_data = json.loads(edl_file.read_text(encoding="utf-8-sig")) if edl_file.is_file() else {"ranges": _resolve_clip_ranges(clip)}
    fps = int(edl_data.get("fps") or 30)
    total_dur = float(edl_data.get("total_duration_s") or clip.get("duration_seconds") or 10.0)
    s0 = max(0.0, round(float(start_sec), 3))
    d0 = max(0.5, round(float(dur_sec or 2.5), 3))
    e0 = round(min(total_dur, float(end_sec) if end_sec is not None else (s0 + d0)), 3)
    if e0 <= s0:
        e0 = round(s0 + 1.5, 3)

    edit_file = preview_dir / "edit-data.json"
    if edit_file.is_file():
        edit_data = json.loads(edit_file.read_text(encoding="utf-8-sig"))
    else:
        transcript = load_transcript(job, clip_id)
        ws_words = extract_output_words_from_clip(transcript, edl_data, emphasis_words=(clip.get("presentation") or {}).get("emphasisWords") or [])
        edit_data = build_shortform_edit_data(clip, edl_data, ws_words, style_from_presentation(clip), fps=fps)

    asset_rel = ""
    if norm_kind in {"insert", "behind_image", "split"}:
        assets_dir = job / "assets" / clip_id
        assets_dir.mkdir(parents=True, exist_ok=True)
        stamp = int(time.time() * 1000)
        if data_base64:
            payload_b64 = data_base64.split(",", 1)[1] if "," in data_base64 else data_base64
            raw_bytes = base64.b64decode(payload_b64)
            ext = Path(filename or "asset.png").suffix.lower() or ".png"
            if ext not in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".webm"}:
                ext = ".png"
            safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "-", Path(filename or "visual").stem)[:32].strip("-") or "visual"
            dest = assets_dir / f"{stamp}-{safe_stem}{ext}"
            dest.write_bytes(raw_bytes)
            asset_rel = f"assets/{clip_id}/{dest.name}"
        elif src_path:
            cand = Path(src_path)
            if not cand.is_absolute():
                cand = (job / src_path).resolve()
            if cand.is_file():
                dest = assets_dir / f"{stamp}-{cand.name}"
                shutil.copy2(cand, dest)
                asset_rel = f"assets/{clip_id}/{dest.name}"
        if not asset_rel and norm_kind in {"insert", "behind_image"}:
            raise ValueError("Envie um arquivo de imagem/vídeo válido para adicionar ao corte.")

    ref = f"manual-{norm_kind}-{int(time.time() * 1000)}"
    clean_label = str(label or "").strip()

    if norm_kind == "insert":
        edit_data.setdefault("inserts", []).append({
            "ref": ref,
            "src": asset_rel,
            "start": s0,
            "end": e0,
            **({"label": clean_label} if clean_label else {}),
        })
    elif norm_kind == "behind_image":
        edit_data.setdefault("behind", []).append({
            "ref": ref,
            "kind": "image",
            "src": asset_rel,
            "start": s0,
            "dur": round(e0 - s0, 3),
        })
    elif norm_kind == "behind_word":
        w_list = [str(w).strip() for w in (words or []) if str(w).strip()]
        if not w_list and clean_label:
            w_list = [p for p in clean_label.split() if p]
        if not w_list:
            raise ValueError("Informe uma palavra ou frase curta para Atrás da Pessoa.")
        edit_data.setdefault("behind", []).append({
            "ref": ref,
            "kind": "words",
            "words": w_list[:3],
            "start": s0,
            "dur": round(e0 - s0, 3),
        })
    elif norm_kind == "split":
        if not edit_data.get("split"):
            edit_data["split"] = {"enabled": True, "mode": "split", "position": "top"}
            if isinstance(edit_data.get("style"), dict):
                edit_data["style"]["edit"] = "split"
        entry = {
            "ref": ref,
            **({"src": asset_rel} if asset_rel else {}),
            **({"label": clean_label} if clean_label else {}),
            "start": s0,
            "end": e0,
        }
        is_vid = bool(asset_rel and asset_rel.lower().endswith((".mp4", ".mov", ".webm", ".mkv")))
        target_key = "splitVideos" if is_vid else "splitInserts"
        edit_data.setdefault(target_key, []).append(entry)

    # Sincroniza janela em presentation.editStyle.cues para RVM ONNX (Atrás da Pessoa) e SFX stem
    pres = dict(clip.get("presentation") or {})
    if norm_kind in {"behind_word", "behind_image"}:
        es = dict(pres.get("editStyle") or {"style": "virada", "cues": []})
        cues_list = list(es.get("cues") or [])
        sf = max(0, int(round(s0 * fps)))
        ef = max(sf + 8, int(round(e0 * fps)))
        cue_txt = (clean_label or " ".join(words or []) or "DESTAQUE")[:40]
        cues_list.append({
            "startFrame": sf,
            "endFrame": ef,
            "behindPerson": True,
            "text": cue_txt,
        })
        es["cues"] = cues_list[-12:]
        pres["editStyle"] = es
        pres["behindPerson"] = True
        clip["presentation"] = pres

    st = _invalidate_clip_approval_and_final(
        plan,
        clip,
        job,
        clip_id,
        edit_data,
        message=f"Ativo visual ({norm_kind}) adicionado em {s0:.1f}s — veja na prévia ao vivo",
    )
    return {"ok": True, "ref": ref, "kind": norm_kind, "editData": edit_data, "state": st}


def remove_visual_asset_from_clip(job_dir: Path | str, clip_id: str, ref: str) -> dict[str, Any]:
    """Remove um ativo visual adicionado ao edit-data.json pelo seu ref."""
    job = Path(job_dir).resolve()
    plan = read_json(job / "edit-plan.json")
    clip = next((c for c in plan.get("clips", []) if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError(f"Corte '{clip_id}' não encontrado.")
    edit_file = work(job, "preview") / clip_id / "edit-data.json"
    edit_data = json.loads(edit_file.read_text(encoding="utf-8-sig")) if edit_file.is_file() else {}
    for key in ("inserts", "behind", "splitInserts", "splitVideos"):
        if isinstance(edit_data.get(key), list):
            edit_data[key] = [x for x in edit_data[key] if x.get("ref") != ref]
    st = _invalidate_clip_approval_and_final(
        plan,
        clip,
        job,
        clip_id,
        edit_data,
        message="Ativo visual removido — prévia ao vivo atualizada",
    )
    return {"ok": True, "ref": ref, "editData": edit_data, "state": st}


def build_shortform_props(
    job_dir: Path | str,
    clip: dict[str, Any],
    manifest_map: dict[str, dict[str, Any]],
    *,
    public_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Constrói props completos de ShortformComposition para o corte."""
    job = Path(job_dir).resolve()
    cid = str(clip.get("id") or clip.get("clip_id"))
    pres = clip.get("presentation") or {}
    preview_dir = work(job, "preview") / cid
    edl_path = preview_dir / "edl.json"
    edl_data = json.loads(edl_path.read_text(encoding="utf-8-sig")) if edl_path.is_file() else {
        "ranges": _resolve_clip_ranges(clip),
    }

    cut_file = preview_dir / "cut.mp4"
    p_info = manifest_map.get(cid, {})
    in_sec = float(clip["source_start_seconds"])
    out_sec = float(clip["source_end_seconds"])

    if cut_file.is_file() and cut_file.stat().st_size > 1024 and public_dir is not None:
        pub_cut = Path(public_dir) / "preview" / cid / "cut.mp4"
        pub_cut.parent.mkdir(parents=True, exist_ok=True)
        if not pub_cut.is_file() or pub_cut.stat().st_size != cut_file.stat().st_size:
            shutil.copy2(cut_file, pub_cut)
        video_src = f"preview/{cid}/cut.mp4"
        cut_dur = probe_duration(cut_file) or float(edl_data.get("total_duration_s") or (out_sec - in_sec))
        in_pt, out_pt, h_start = 0.0, cut_dur, 0.0
    else:
        raw_url = p_info.get("relative_url", f"proxies/{cid}-proxy.mp4")
        video_src = "proxies/" + raw_url.split("proxies/")[-1] if "proxies/" in raw_url else raw_url
        in_pt, out_pt = in_sec, out_sec
        h_start = float(p_info.get("headroom_start", max(0.0, in_sec - 15.0)))

    transcript = load_transcript(job, cid)
    caps_file = preview_dir / "captions.json"
    cues_file = preview_dir / "caption-cues.json"
    edit_file = preview_dir / "edit-data.json"

    emphasis_words = pres.get("emphasisWords") or []
    words = extract_output_words_from_clip(transcript, edl_data, emphasis_words=emphasis_words)
    if caps_file.is_file():
        captions = json.loads(caps_file.read_text(encoding="utf-8-sig"))
    else:
        captions = [
            {
                "text": w["text"],
                "startMs": w["startMs"],
                "endMs": w["endMs"],
                "timestampMs": w["timestampMs"],
                "confidence": w["confidence"],
                **({"emphasized": True, "emphRole": w["emphRole"]} if w.get("emphasized") else {}),
            }
            for w in words
        ]
    cues = json.loads(cues_file.read_text(encoding="utf-8-sig")) if cues_file.is_file() else build_stacked_cues(words)
    style = style_from_presentation(clip)
    edit_data = json.loads(edit_file.read_text(encoding="utf-8-sig")) if edit_file.is_file() else build_shortform_edit_data(clip, edl_data, words, style)

    pub = Path(public_dir) if public_dir is not None else None
    edit_staged = copy.deepcopy(edit_data)
    for bucket in ("inserts", "behind", "splitInserts", "splitVideos", "images"):
        for item in edit_staged.get(bucket) or []:
            if isinstance(item, dict) and item.get("src"):
                item["src"] = _stage_media_src(job, cid, item["src"], public_dir=pub)
    if isinstance(edit_staged.get("soundtrack"), dict) and edit_staged["soundtrack"].get("file"):
        edit_staged["soundtrack"]["file"] = _stage_media_src(
            job, cid, edit_staged["soundtrack"]["file"], public_dir=pub
        )

    ver = int(clip.get("version", 1))
    matting_overlays = load_matting_overlays(job, cid, ver)
    if pub is not None:
        for ov in matting_overlays:
            if not ov.get("fallback") and ov.get("matteSrc"):
                ov["matteSrc"] = _stage_media_src(job, cid, ov["matteSrc"], public_dir=pub)

    sfx_src: str | None = None
    sfx_wav = work(job, "sfx") / f"{cid}.wav"
    if sfx_wav.is_file() and sfx_wav.stat().st_size > 44:
        sfx_src = _stage_media_src(job, cid, f"sfx/{cid}.wav", public_dir=pub)

    track_file = preview_dir / "track.json"
    track = json.loads(track_file.read_text(encoding="utf-8-sig")) if track_file.is_file() else []
    if edl_data.get("ranges"):
        from .clip_editor import ensure_framing
        ensure_framing(job, cid)  # corte vestido antes do enquadramento automático atual: calcula agora
    if (preview_dir / "track-source.json").is_file() and edl_data.get("ranges"):
        # Mesmo tracking da prévia do painel (dress), remapeado pela imagem (J/L-cut).
        from .clip_editor import _remap_track
        from .joins import joins_of
        track = _remap_track(job, cid, edl_data["ranges"], joins_of(pres)) or track
    jt = edl_data.get("jcut_timeline") or []
    fps = int(edl_data.get("fps") or 30)
    cut_frames = [round(float(r.get("video_start_in_output", 0.0)) * fps) for i, r in enumerate(jt) if i > 0]

    return {
        "clipId": cid,
        "title": str(clip.get("title") or cid),
        "videoSrc": video_src,
        "inPointSeconds": round(in_pt, 3),
        "outPointSeconds": round(out_pt, 3),
        "proxyHeadroomStart": round(h_start, 3),
        **framing_props(clip),  # planos que não cobrem o corte editado ficam de fora (automático), como na prévia
        "captions": captions,
        "cues": cues,
        "editData": edit_staged,
        "track": track,
        "mattingOverlays": matting_overlays,
        **({"sfxSrc": sfx_src} if sfx_src else {}),
        "cutFrames": cut_frames,
        "transitions": _transition_points(job, cid),
    }


def _transition_points(job: Path, cid: str) -> list[dict[str, Any]]:
    from .transitions import points_for_job

    try:
        return points_for_job(job, cid)
    except Exception as err:  # noqa: BLE001 - transição nunca derruba a prévia nem o render
        print(f"[clipforge] transições de {cid} ignoradas: {err}", file=sys.stderr)
        return []


def render_fase2_mp4(
    job_dir: Path | str,
    clip_id: str,
    *,
    workspace: Path | str = ".",
) -> dict[str, Any]:
    """Renderiza o MP4 vertical Fase 2 via Remotion (ShortformComposition), SFX stem e RVM ONNX para o painel e entrega."""
    job = Path(job_dir).resolve()
    ws = Path(workspace).resolve()
    plan_path = job / "edit-plan.json"
    plan = read_json(plan_path)
    clip = next((c for c in plan.get("clips", []) if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError(f"Corte '{clip_id}' não encontrado.")

    from .studio import generate_remotion_root_file, get_passed_candidates, load_proxy_manifest

    manifest_map = {m["clip_id"]: m for m in load_proxy_manifest(job)}
    cands = get_passed_candidates(job)
    generate_remotion_root_file(job, cands, remotion_dir=ws / "remotion")

    preview_dir = work(job, "preview") / clip_id
    edl_path = preview_dir / "edl.json"
    edl_data = json.loads(edl_path.read_text(encoding="utf-8-sig")) if edl_path.is_file() else {}
    edit_file = preview_dir / "edit-data.json"
    edit_data = json.loads(edit_file.read_text(encoding="utf-8-sig")) if edit_file.is_file() else {}
    fps = float(edl_data.get("fps") or 30)

    try:
        generate_sfx_stem(job, clip_id, clean_disabled=True, fps=fps)
    except Exception:
        pass

    pres = clip.get("presentation") or {}
    has_behind = bool(
        edit_data.get("behind")
        or pres.get("behindPerson")
        or any(c.get("behindPerson") for c in (pres.get("editStyle") or {}).get("cues") or [])
    )
    if has_behind:
        try:
            generate_matting_for_clip(job, clip_id, workspace=ws, fps=fps, write_verify_strips=False)
        except Exception:
            pass

    out_mp4 = work(job, "renders-tecnico") / f"{clip_id}-shortform-vertical.mp4"
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    props = build_shortform_props(job, clip, manifest_map, public_dir=ws / "public")
    node_bin, _, browser = runtime_paths(ws)

    with tempfile.TemporaryDirectory() as tmp:
        spec_file = Path(tmp) / "render_fase2.json"
        spec_file.write_text(json.dumps({
            "entryPoint": str((ws / "remotion" / "index.ts").resolve()),
            "publicDir": str((ws / "public").resolve()),
            "browserExecutable": str(browser),
            "videos": [{
                "id": f"{clip_id}-shortform-vertical",
                "output": str(out_mp4),
                "props": props,
            }],
        }), encoding="utf-8")
        proc = subprocess.run(
            [node_bin, str(ws / "remotion" / "scripts" / "render_batch.mjs"), "--spec", str(spec_file)],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            err_tail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[-600:]
            raise RuntimeError(f"Falha no render Remotion: {err_tail}")

    try:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(out_mp4), "-map", "0:v:0", "-frames:v", "1", "-update", "1", str(out_mp4.with_suffix(".png"))],
            check=True,
            capture_output=True,
        )
    except Exception:
        pass

    try:
        rel_render = out_mp4.relative_to(job).as_posix()
    except ValueError:
        rel_render = out_mp4.as_posix()
    clip["render_path"] = rel_render
    clip["render_status"] = "passed"
    Gatekeeper().validator.validate(plan)
    write_json(plan_path, plan)

    state_file = preview_dir / "state.json"
    if state_file.is_file():
        st = json.loads(state_file.read_text(encoding="utf-8-sig"))
        st["finalVideo"] = f"../final/{clip_id}.mp4"
        st["finalStale"] = False
        st["renderStatus"] = "passed"
        st["finalOutputPath"] = out_mp4.as_posix()
        st["phase"] = 2
        st["message"] = f"MP4 Fase 2 salvo em {out_mp4.as_posix()}"
        state_file.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")

    return {"ok": True, "clip_id": clip_id, "output": out_mp4.as_posix(), "final_url": "/final"}
