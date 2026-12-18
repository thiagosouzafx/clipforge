"""Painel Web local de revisão visual por lote (B2) reutilizando proxies e componentes reais Remotion."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .jobpaths import delivery, work
from .contact_sheet import generate_contact_sheet
from .nle_session import (
    add_visual_asset_to_clip,
    apply_nle_ranges_to_plan,
    apply_style_to_plan,
    approve_clip_in_plan,
    auto_split_clip_ranges,
    gen_thumbs,
    gen_waveform,
    prepare_nle_session,
    probe_duration,
    remove_visual_asset_from_clip,
    render_fase2_mp4,
    style_from_presentation,
)
from .evidence import apply_adjustments, compute_emphasis_metrics, query as query_transcript
from .matting import load_matting_overlays
from .media_search import search_and_download
from .production import runtime_paths, vertical_props
from .review_panel_ui import REVIEW_PANEL_HTML
from .review_batch import BatchRenderer, build_batch, discard_clip, request_change
from . import clip_editor
from .runtime import operation_lock, read_json, write_json
from .studio import (
    export_subtitles_for_candidates,
    generate_remotion_root_file,
    get_passed_candidates,
    load_proxy_manifest,
)

MIME_BY_EXT = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".svg": "image/svg+xml",
    ".ttf": "font/ttf",
    ".woff2": "font/woff2",
}


HOOK_MODELS = ("podcast", "impacto", "editorial", "minimal")
CAPTION_PRESETS = ("widescreen-clean", "karaoke-rise", "stacked", "scatter", "editorial-spotlight")
EDIT_STYLES = ("virada", "evidencia", "dialogo", "relato", "cadencia")

EDIT_STYLE_SAMPLE_TEXT = {
    "virada": "Virada de chave",
    "evidencia": "Fato comprovado",
    "dialogo": "Pergunta direta",
    "relato": "História real",
    "cadencia": "Escute isso.",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_rel(path: Path, base: Path) -> str | None:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return None

    def resolve_fonts_dir(self) -> Path | None:
        for candidate in (
            self.workspace / "public" / "fonts",
            Path(__file__).resolve().parent.parent / "public" / "fonts",
        ):
            if candidate.is_dir():
                return candidate
        return None


def generate_clip_style_samples(
    job_dir: Path | str,
    clip_id: str,
    *,
    workspace: Path | str = ".",
    browser_executable: Path | str | None = None,
) -> dict[str, Any]:
    """Gera amostras reais dos 4 hooks, 5 legendas e 5 estilos usando o próprio motor Remotion sobre o corte."""
    job = Path(job_dir).resolve()
    ws = Path(workspace).resolve()
    plan = read_json(job / "edit-plan.json")
    clip = next((c for c in plan["clips"] if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError(f"Corte '{clip_id}' ausente.")

    manifest = {m["clip_id"]: m for m in load_proxy_manifest(job)}
    proxy = manifest.get(clip_id)
    if not proxy:
        raise ValueError(f"Proxy ausente para '{clip_id}'.")

    in_sec = float(clip["source_start_seconds"])
    out_sec = float(clip["source_end_seconds"])
    dur_frames = max(30, round((out_sec - in_sec) * 30))
    raw_url = proxy.get("relative_url", f"proxies/{clip_id}-proxy.mp4")
    video_src = "proxies/" + raw_url.split("proxies/")[-1] if "proxies/" in raw_url else raw_url
    base_pres = dict(clip.get("presentation", {}))

    sample_dir = work(job, "review-samples") / f"{clip_id}-v{clip['version']}"
    sample_dir.mkdir(parents=True, exist_ok=True)
    comp_id = f"{clip_id}-vertical"

    base_props = {
        **vertical_props(clip),
        **{k: base_pres[k] for k in ("staticCameraX", "scenes") if k in base_pres},
        "videoSrc": video_src,
        "proxyHeadroomStart": float(proxy.get("headroom_start", in_sec)),
        "proxyHeadroomEnd": float(proxy.get("headroom_end", out_sec)),
        "showHud": False,
    }

    # Quadro representativo para legenda com ênfase real
    em_list = base_pres.get("emphasisWords") or []
    cap_frame = (
        max(0, min(dur_frames - 1, round((float(em_list[0]["sourceStart"]) - in_sec + 0.08) * 30)))
        if em_list
        else min(dur_frames - 1, 36)
    )
    hook_frame = min(dur_frames - 1, 33)
    style_frame = min(dur_frames - 1, max(36, round(dur_frames * 0.45)))

    stills_req: list[dict[str, Any]] = []
    manifest_rows: list[dict[str, Any]] = []

    for preset in CAPTION_PRESETS:
        fname = f"caption-{preset}.png"
        props = {**base_props, "captionPreset": preset}
        props.pop("openingHook", None)  # amostra de legenda limpa sem disputar atenção com tarja de hook
        stills_req.append({"id": comp_id, "frame": cap_frame, "output": str(sample_dir / fname), "props": props})
        manifest_rows.append({"kind": "caption", "id": preset, "file": fname, "frame": cap_frame})

    base_hook = dict(base_pres.get("openingHook") or {"lines": [clip["title"][:28]]})
    for h_model in HOOK_MODELS:
        fname = f"hook-{h_model}.png"
        props = {**base_props, "openingHook": {**base_hook, "model": h_model}}
        stills_req.append({"id": comp_id, "frame": hook_frame, "output": str(sample_dir / fname), "props": props})
        manifest_rows.append({"kind": "hook", "id": h_model, "file": fname, "frame": hook_frame})

    for st_name in EDIT_STYLES:
        fname = f"style-{st_name}.png"
        cue_s = max(0, style_frame - 12)
        cue_e = min(dur_frames, cue_s + 38)
        props = {
            **base_props,
            "editStyle": {"style": st_name, "cues": [{"startFrame": cue_s, "endFrame": cue_e, "text": EDIT_STYLE_SAMPLE_TEXT[st_name]}]},
        }
        props.pop("openingHook", None)
        stills_req.append({"id": comp_id, "frame": style_frame, "output": str(sample_dir / fname), "props": props})
        manifest_rows.append({"kind": "style", "id": st_name, "file": fname, "frame": style_frame})

    node_bin, _, default_browser = runtime_paths(ws, browser_executable)
    batch_script = ws / "remotion/scripts/render_batch.mjs"
    with tempfile.TemporaryDirectory() as tmp_dir:
        spec_file = Path(tmp_dir) / "samples_spec.json"
        write_json(spec_file, {
            "entryPoint": str((ws / "remotion/index.ts").resolve()),
            "publicDir": str((ws / "public").resolve()),
            "browserExecutable": str(default_browser),
            "stills": stills_req,
        })
        subprocess.run(
            [node_bin, str(batch_script), "--spec", str(spec_file)],
            cwd=str(ws),
            check=True,
            capture_output=True,
            text=True,
            timeout=240,
        )

    out_manifest = {
        "clip_id": clip_id,
        "version": clip["version"],
        "generated_at": _now_iso(),
        "items": manifest_rows,
    }
    write_json(sample_dir / "samples.json", out_manifest)
    return out_manifest


class ReviewPanelService:
    """Camada transacional de estado, notas, reconciliação e atualização de prévias do Painel Web (B2)."""

    def __init__(self, job_dir: Path | str, workspace: Path | str = ".") -> None:
        self.job_dir = Path(job_dir).resolve()
        self.workspace = Path(workspace).resolve()
        self.plan_path = self.job_dir / "edit-plan.json"
        self.transcript_path = self.job_dir / "transcript.json"
        self.notes_path = self.job_dir / "review-notes.json"
        self.preview_root = work(self.job_dir, "preview")
        self.active_clip_file = self.preview_root / "active_clip.txt"

    def resolve_assets_dir(self) -> Path | None:
        for candidate in (
            self.workspace / "assets" / "preview",
            Path(__file__).resolve().parent.parent / "assets" / "preview",
        ):
            if (candidate / "index.html").is_file():
                return candidate
        return None

    def resolve_fonts_dir(self) -> Path | None:
        for candidate in (
            self.workspace / "public" / "fonts",
            Path(__file__).resolve().parent.parent / "public" / "fonts",
        ):
            if candidate.is_dir():
                return candidate
        return None

    def resolve_panel_dir(self) -> Path | None:
        """Build do painel novo (panel/ → assets/panel), servido em /."""
        for candidate in (
            self.workspace / "assets" / "panel",
            Path(__file__).resolve().parent.parent / "assets" / "panel",
        ):
            if (candidate / "index.html").is_file():
                return candidate
        return None

    def resolve_clip_preview(self, clip_id: str) -> Path | None:
        """Prévia existente de um corte qualquer do lote: MP4 final, senão cut.mp4 da sessão NLE."""
        final = self.resolve_final_video(clip_id)
        if final:
            return final
        cut = self.preview_root / clip_id / "cut.mp4"
        return cut if cut.is_file() else None

    def get_active_clip_id(self, plan: dict[str, Any] | None = None) -> str:
        plan_obj = plan or (read_json(self.plan_path) if self.plan_path.is_file() else {"clips": []})
        clips = plan_obj.get("clips", [])
        valid_ids = [c["id"] for c in clips]
        if self.active_clip_file.is_file():
            saved = self.active_clip_file.read_text(encoding="utf-8").strip()
            if saved in valid_ids:
                return saved
        for c in clips:
            if c.get("curation_status") == "passed":
                return c["id"]
        return valid_ids[0] if valid_ids else ""

    def select_clip(self, clip_id: str) -> dict[str, Any]:
        plan = read_json(self.plan_path)
        if not any(c["id"] == clip_id for c in plan.get("clips", [])):
            raise ValueError(f"Corte '{clip_id}' ausente.")
        self.preview_root.mkdir(parents=True, exist_ok=True)
        self.active_clip_file.write_text(clip_id, encoding="utf-8")
        return {"ok": True, "clip_id": clip_id, "state": self.get_nle_state(clip_id, plan=plan)}

    def get_nle_state(self, clip_id: str, *, plan: dict[str, Any] | None = None) -> dict[str, Any]:
        plan_obj = plan or (read_json(self.plan_path) if self.plan_path.is_file() else {"clips": []})
        clip = next((c for c in plan_obj.get("clips", []) if c["id"] == clip_id), None)
        pdir = self.preview_root / clip_id
        state_file = pdir / "state.json"
        edl_file = pdir / "edl.json"

        state: dict[str, Any] = json.loads(state_file.read_text(encoding="utf-8-sig")) if state_file.is_file() else {}
        edl: dict[str, Any] = json.loads(edl_file.read_text(encoding="utf-8-sig")) if edl_file.is_file() else {}

        if clip is not None and not state:
            pres = clip.get("presentation") or {}
            state = {
                "clipId": clip_id,
                "project": f"{plan_obj.get('project_id', 'ClipForge Studio')} · {clip['title']}",
                "message": f"v{clip['version']} · aguardando preparação da timeline NLE",
                "phase": 2 if pres.get("shortformStyle") else 1,
                "awaitingStyle": not bool(pres.get("shortformStyle")),
                "fps": 30,
                "video": "cut.mp4" if (pdir / "cut.mp4").is_file() else None,
                "captions": "captions.json" if (pdir / "captions.json").is_file() else None,
                "cues": "caption-cues.json" if (pdir / "caption-cues.json").is_file() else None,
                "editData": "edit-data.json" if (pdir / "edit-data.json").is_file() else None,
                "finalVideo": None,
                "staticCameraX": pres.get("staticCameraX"),
                "scenes": pres.get("scenes"),
                "sourceDurations": {"main": float((plan_obj.get("source") or {}).get("duration_seconds") or 0.0)},
                "style": style_from_presentation(clip),
            }
        if clip is not None and not edl:
            pres = clip.get("presentation") or {}
            intervals = pres.get("sourceIntervals")
            if isinstance(intervals, list) and intervals:
                ranges = [
                    {"source": "main", "start": float(it["sourceStart"]), "end": float(it["sourceEnd"]), "beat": it.get("speaker") or clip["title"]}
                    for it in intervals
                ]
            else:
                ranges = [{"source": "main", "start": float(clip["source_start_seconds"]), "end": float(clip["source_end_seconds"]), "beat": clip["title"]}]
            edl = {"fps": 30, "ranges": ranges}

        mtimes: dict[str, float] = {}
        for key, rel in (
            ("video", state.get("video")),
            ("captions", state.get("captions")),
            ("cues", state.get("cues") or "caption-cues.json"),
            ("editData", state.get("editData")),
        ):
            if rel and isinstance(rel, str):
                fp = pdir / rel
                if fp.is_file():
                    mtimes[key] = fp.stat().st_mtime
        final_file = self.resolve_final_video(clip_id, plan=plan_obj, state=state)
        if final_file and final_file.is_file():
            mtimes["finalVideo"] = final_file.stat().st_mtime

        cut_file = pdir / (state.get("video") or "cut.mp4")
        vid_dur = probe_duration(cut_file) if cut_file.is_file() else 0.0
        has_pending = (pdir / "preview_edits.json").is_file() or (pdir / "preview_style.json").is_file()
        return {
            "clipId": clip_id,
            "state": state,
            "edl": edl,
            "mtimes": mtimes,
            "videoDuration": vid_dur,
            "hasPendingEdits": has_pending,
        }

    def resolve_final_video(
        self,
        clip_id: str,
        *,
        plan: dict[str, Any] | None = None,
        state: dict[str, Any] | None = None,
    ) -> Path | None:
        st = state
        if st is None:
            st_file = self.preview_root / clip_id / "state.json"
            if st_file.is_file():
                try:
                    st = json.loads(st_file.read_text(encoding="utf-8-sig"))
                except Exception:
                    st = None
        if st and (st.get("finalStale") or ("finalVideo" in st and st.get("finalVideo") is None)):
            return None
        plan_obj = plan or (read_json(self.plan_path) if self.plan_path.is_file() else {"clips": []})
        clip = next((c for c in plan_obj.get("clips", []) if c["id"] == clip_id), None)
        candidates: list[Path] = [work(self.job_dir, "renders-tecnico") / f"{clip_id}-shortform-vertical.mp4"]
        if clip and clip.get("render_path"):
            rp = Path(clip["render_path"])
            candidates.append(rp if rp.is_absolute() else (self.job_dir / rp))
        if st and st.get("finalVideo") and not str(st["finalVideo"]).startswith("../"):
            candidates.append(self.preview_root / clip_id / str(st["finalVideo"]))
        for c in candidates:
            if c.is_file():
                return c.resolve()
        return None

    def resolve_fonts_dir(self) -> Path | None:
        for candidate in (
            self.workspace / "public" / "fonts",
            Path(__file__).resolve().parent.parent / "public" / "fonts",
        ):
            if candidate.is_dir():
                return candidate
        return None

    def save_nle_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        cid = str(payload.get("clip_id") or self.get_active_clip_id())
        pdir = self.preview_root / cid
        pdir.mkdir(parents=True, exist_ok=True)
        fname = "preview_style.json" if payload.get("type") == "style-setup" else "preview_edits.json"
        out_f = pdir / fname
        out_f.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ok": True, "clip_id": cid, "saved": fname}

    def apply_nle(self, payload: dict[str, Any]) -> dict[str, Any]:
        cid = str(payload.get("clip_id") or self.get_active_clip_id())
        ranges = (payload.get("edl") or {}).get("ranges") or []
        snap = bool(payload.get("snap", True))
        notes = payload.get("notes") or []
        with operation_lock(self.plan_path.with_suffix(".lock")):
            res = apply_nle_ranges_to_plan(self.job_dir, cid, ranges, snap=snap, notes=notes)
            if notes:
                store = self._load_notes()
                rec = store.setdefault("clips", {}).setdefault(cid, {})
                history = rec.setdefault("nle_notes", [])
                history.append({"saved_at": _now_iso(), "version": res["version"], "notes": notes})
                self._save_notes(store)
        return res

    def apply_style(self, payload: dict[str, Any]) -> dict[str, Any]:
        cid = str(payload.get("clip_id") or self.get_active_clip_id())
        with operation_lock(self.plan_path.with_suffix(".lock")):
            state = apply_style_to_plan(self.job_dir, cid, payload)
        return {"ok": True, "clip_id": cid, "state": state}

    def auto_split(self, payload: dict[str, Any]) -> dict[str, Any]:
        cid = str(payload.get("clip_id") or payload.get("clipId") or self.get_active_clip_id())
        min_pause = float(payload.get("min_pause", 0.45))
        apply_now = bool(payload.get("apply", True))
        with operation_lock(self.plan_path.with_suffix(".lock")):
            return auto_split_clip_ranges(self.job_dir, cid, min_pause=min_pause, apply_now=apply_now)

    def approve_clip(self, payload: dict[str, Any]) -> dict[str, Any]:
        cid = str(payload.get("clip_id") or payload.get("clipId") or self.get_active_clip_id())
        note = str(payload.get("note") or "Aprovado pelo usuário no ClipForge Studio.")
        with operation_lock(self.plan_path.with_suffix(".lock")):
            return approve_clip_in_plan(self.job_dir, cid, note=note)

    def add_visual_asset(self, payload: dict[str, Any]) -> dict[str, Any]:
        cid = str(payload.get("clip_id") or payload.get("clipId") or self.get_active_clip_id())
        with operation_lock(self.plan_path.with_suffix(".lock")):
            return add_visual_asset_to_clip(
                self.job_dir,
                cid,
                kind=str(payload.get("kind") or "insert"),
                start_sec=float(payload.get("start") or 0.0),
                end_sec=float(payload["end"]) if payload.get("end") is not None else None,
                dur_sec=float(payload.get("dur") or 2.5),
                label=str(payload.get("label") or ""),
                words=payload.get("words") if isinstance(payload.get("words"), list) else None,
                src_path=payload.get("src_path"),
                filename=payload.get("filename"),
                data_base64=payload.get("data_base64"),
            )

    def remove_visual_asset(self, payload: dict[str, Any]) -> dict[str, Any]:
        cid = str(payload.get("clip_id") or payload.get("clipId") or self.get_active_clip_id())
        ref = str(payload.get("ref") or "")
        with operation_lock(self.plan_path.with_suffix(".lock")):
            return remove_visual_asset_from_clip(self.job_dir, cid, ref)

    def search_media(self, payload: dict[str, Any]) -> dict[str, Any]:
        cid = str(payload.get("clip_id") or payload.get("clipId") or self.get_active_clip_id())
        query = str(payload.get("query") or "").strip()
        if not query:
            raise ValueError("Informe uma busca (ex.: 'urna eletrônica', 'inteligência artificial').")
        source = str(payload.get("source") or "auto")
        count = max(1, min(int(payload.get("count") or 4), 8))
        orientation = payload.get("orientation")
        out_dir = self.job_dir / "assets" / cid / "search"
        items = search_and_download(
            query,
            out_dir,
            source=source,
            count=count,
            orientation=orientation,
            workspace=self.workspace,
        )
        enriched = []
        for it in items:
            rel = f"assets/{cid}/search/{it['filename']}"
            enriched.append({
                **it,
                "src": rel,
                "preview_url": f"/media/{rel}",
            })
        return {"ok": True, "clip_id": cid, "query": query, "items": enriched}

    def _load_notes(self) -> dict[str, Any]:
        if not self.notes_path.exists():
            return {"clips": {}}
        return read_json(self.notes_path)

    def _save_notes(self, store: dict[str, Any]) -> None:
        write_json(self.notes_path, store)

    def get_state(self) -> dict[str, Any]:
        plan = read_json(self.plan_path)
        transcript = read_json(self.transcript_path) if self.transcript_path.exists() else {"segments": []}
        manifest = {m["clip_id"]: m for m in load_proxy_manifest(self.job_dir)}
        notes_store = self._load_notes().get("clips", {})

        clips_out: list[dict[str, Any]] = []
        for clip in plan.get("clips", []):
            cid = clip["id"]
            ver = int(clip["version"])
            p_info = manifest.get(cid, {})
            words = query_transcript(
                transcript,
                float(clip["source_start_seconds"]),
                float(clip["source_end_seconds"]),
                words=True,
            ) if transcript.get("segments") else []

            record = notes_store.get(cid, {})
            draft = record.get("draft")
            applied = record.get("applied")
            preview_rec = record.get("preview")
            rec_pending = record.get("reconciliation_pending")

            sheet_file = work(self.job_dir, "contact-sheets") / f"{cid}-v{ver}.png"
            sheet_url = f"/contact-sheets/{cid}-v{ver}.png" if sheet_file.is_file() else None

            samples_dir = work(self.job_dir, "review-samples") / f"{cid}-v{ver}"
            samples_map: dict[str, Any] = {}
            samples_manifest = samples_dir / "samples.json"
            if samples_manifest.is_file():
                s_data = read_json(samples_manifest)
                for row in s_data.get("items", []):
                    key = f"{row['kind']}:{row['id']}"
                    samples_map[key] = {
                        **row,
                        "image_url": f"/samples/{cid}-v{ver}/{row['file']}",
                    }

            is_saved = bool(draft or rec_pending)
            is_applied = bool(applied and int(applied.get("version", -1)) == ver)
            is_preview_updated = bool(
                (preview_rec and int(preview_rec.get("version", -1)) == ver)
                or (sheet_url and not draft)
            )
            reconcile_req = bool(
                (rec_pending and int(rec_pending.get("base_version", ver)) != ver)
                or (draft and int(draft.get("base_version", ver)) != ver)
            )

            sfx_wav = work(self.job_dir, "sfx") / f"{cid}.wav"
            sfx_report_file = work(self.job_dir, "sfx") / f"{cid}.sfx.json"
            sfx_report = read_json(sfx_report_file) if sfx_report_file.is_file() else None
            matting_overlays = load_matting_overlays(self.job_dir, cid, ver)

            baseline_em = record.get("curator_emphasis_baseline")
            if baseline_em is None:
                baseline_em = list((clip.get("presentation") or {}).get("emphasisWords") or [])
            current_em = list((clip.get("presentation") or {}).get("emphasisWords") or [])
            emph_metrics = compute_emphasis_metrics(baseline_em, current_em)

            pres = clip.get("presentation", {})
            clips_out.append({
                "id": cid,
                "version": ver,
                "title": clip["title"],
                "source_start_seconds": clip["source_start_seconds"],
                "source_end_seconds": clip["source_end_seconds"],
                "duration_seconds": clip["duration_seconds"],
                "durationSec": clip["duration_seconds"],
                "captionPreset": pres.get("captionPreset"),
                "editStyle": (pres.get("editStyle") or {}).get("style"),
                "curation_status": clip.get("curation_status"),
                "human_decision": clip.get("human_decision", "pending"),
                "render_status": clip.get("render_status", "not_started"),
                "takes_count": len(pres.get("sourceIntervals") or [1]),
                "shortform_style": pres.get("shortformStyle"),
                "final_video_available": bool(self.resolve_final_video(cid, plan=plan)),
                "nle_notes_count": len(record.get("nle_notes") or []),
                "presentation": pres,
                "proxy_headroom_start": p_info.get("headroom_start", clip["source_start_seconds"]),
                "proxy_headroom_end": p_info.get("headroom_end", clip["source_end_seconds"]),
                "proxy_available": bool(p_info),
                "transcript_words": words,
                "contact_sheet_url": sheet_url,
                "sfx_url": f"/sfx/{cid}" if sfx_wav.is_file() else None,
                "sfx_report": sfx_report,
                "matting_overlays": matting_overlays,
                "emphasis_metrics": emph_metrics,
                "samples_map": samples_map,
                "note_record": record,
                "review_status": {
                    "saved": is_saved,
                    "applied": is_applied,
                    "preview_updated": is_preview_updated,
                    "reconciliation_required": reconcile_req,
                },
            })

        pilot_metrics = {"kept": 0, "swapped": 0, "removed": 0, "added": 0, "baseline_count": 0, "final_count": 0}
        for c_item in clips_out:
            em_m = c_item["emphasis_metrics"]
            for k in pilot_metrics:
                pilot_metrics[k] += int(em_m.get(k, 0))

        active_cid = self.get_active_clip_id(plan)
        nle_state = self.get_nle_state(active_cid, plan=plan) if active_cid else {
            "clipId": "", "state": {}, "edl": {}, "mtimes": {}, "videoDuration": 0.0, "hasPendingEdits": False,
        }

        return {
            "project_id": plan.get("project_id"),
            "schema_version": plan.get("schema_version"),
            "pilot_emphasis_metrics": pilot_metrics,
            "clips": clips_out,
            **nle_state,
        }

    def save_draft(self, payload: dict[str, Any]) -> dict[str, Any]:
        cid = str(payload["clipId"])
        plan = read_json(self.plan_path)
        clip = next((c for c in plan["clips"] if c["id"] == cid), None)
        if clip is None:
            raise ValueError(f"Corte '{cid}' ausente no plano.")
        base_ver = int(payload.get("baseVersion", clip["version"]))
        interval = [float(payload["interval"][0]), float(payload["interval"][1])]
        if interval[1] < interval[0]:
            raise ValueError("Intervalo marcado inválido (fim anterior ao início).")
        note = str(payload.get("note", ""))
        presentation = payload.get("presentation", clip.get("presentation", {}))

        with operation_lock(self.notes_path.with_suffix(".lock")):
            store = self._load_notes()
            rec = store.setdefault("clips", {}).setdefault(cid, {})
            if "curator_emphasis_baseline" not in rec:
                rec["curator_emphasis_baseline"] = list((clip.get("presentation") or {}).get("emphasisWords") or [])
            rec["draft"] = {
                "saved_at": _now_iso(),
                "base_version": base_ver,
                "interval": interval,
                "note": note,
                "presentation": presentation,
            }
            self._save_notes(store)
        return {"status": "saved", "clip_id": cid, "base_version": base_ver, "message": "Rascunho e nota salvos (Salvo)."}

    def apply_adjustment(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        cid = str(payload["clipId"])
        expected_version = int(payload["expectedVersion"])
        interval = [float(payload["interval"][0]), float(payload["interval"][1])]
        if interval[1] < interval[0]:
            raise ValueError("Intervalo marcado inválido.")
        note = str(payload.get("note", ""))

        plan = read_json(self.plan_path)
        clip = next((c for c in plan["clips"] if c["id"] == cid), None)
        if clip is None:
            return 404, {"status": "not_found", "error": f"Corte '{cid}' não encontrado."}

        presentation = payload.get("presentation", clip.get("presentation", {}))
        current_ver = int(clip["version"])

        # Versão antiga aberta no painel: preserva nota/intervalo e exige reconciliação explícita
        if expected_version != current_ver:
            with operation_lock(self.notes_path.with_suffix(".lock")):
                store = self._load_notes()
                rec = store.setdefault("clips", {}).setdefault(cid, {})
                rec["reconciliation_pending"] = {
                    "saved_at": _now_iso(),
                    "base_version": expected_version,
                    "current_version": current_ver,
                    "interval": interval,
                    "note": note,
                    "presentation": presentation,
                }
                self._save_notes(store)
            return 409, {
                "status": "reconciliation_required",
                "clip_id": cid,
                "expected_version": expected_version,
                "current_version": current_ver,
                "current_presentation": clip.get("presentation", {}),
                "preserved_note": note,
                "preserved_interval": interval,
                "message": f"Versão alterada de v{expected_version} para v{current_ver}; nota preservada para reconciliação.",
            }

        prev_emphasis = list((clip.get("presentation") or {}).get("emphasisWords") or [])
        request_dir = self.job_dir / "panel-requests"
        request_dir.mkdir(parents=True, exist_ok=True)
        req_file = request_dir / f"{cid}-v{expected_version}.json"
        write_json(req_file, [{
            "id": cid,
            "expected_version": expected_version,
            "presentation": presentation,
        }])
        result = apply_adjustments(self.plan_path, self.transcript_path, req_file)
        updated_plan = read_json(self.plan_path)
        new_clip = next(c for c in updated_plan["clips"] if c["id"] == cid)
        new_ver = int(new_clip["version"])

        with operation_lock(self.notes_path.with_suffix(".lock")):
            store = self._load_notes()
            rec = store.setdefault("clips", {}).setdefault(cid, {})
            if "curator_emphasis_baseline" not in rec:
                rec["curator_emphasis_baseline"] = prev_emphasis
            em_metrics = compute_emphasis_metrics(
                rec["curator_emphasis_baseline"],
                list((new_clip.get("presentation") or {}).get("emphasisWords") or []),
            )
            rec.pop("draft", None)
            rec.pop("reconciliation_pending", None)
            rec["applied"] = {
                "version": new_ver,
                "previous_version": expected_version,
                "applied_at": _now_iso(),
                "interval": interval,
                "note": note,
                "status": result.get("status"),
                "emphasis_metrics": em_metrics,
            }
            self._save_notes(store)

        return 200, {
            "status": "applied",
            "clip_id": cid,
            "version": new_ver,
            "evidence_status": result.get("status"),
            "message": f"Mudança aplicada no plano (v{new_ver}). Atualize a prévia quando pronto.",
        }

    def refresh_preview(self, clip_id: str, *, render_sheet: bool = True) -> dict[str, Any]:
        plan = read_json(self.plan_path)
        clip = next((c for c in plan["clips"] if c["id"] == clip_id), None)
        if clip is None:
            raise ValueError(f"Corte '{clip_id}' não encontrado.")
        candidates = get_passed_candidates(self.job_dir)
        export_subtitles_for_candidates(self.job_dir, candidates, remotion_dir=self.workspace / "remotion")
        generate_remotion_root_file(self.job_dir, candidates, remotion_dir=self.workspace / "remotion")
        sheet_info = None
        if render_sheet:
            sheet_info = generate_contact_sheet(self.job_dir, clip_id, workspace=self.workspace)

        with operation_lock(self.notes_path.with_suffix(".lock")):
            store = self._load_notes()
            rec = store.setdefault("clips", {}).setdefault(clip_id, {})
            rec["preview"] = {
                "version": int(clip["version"]),
                "updated_at": _now_iso(),
                "contact_sheet": sheet_info["image"] if sheet_info else None,
            }
            self._save_notes(store)

        return {
            "status": "preview_updated",
            "clip_id": clip_id,
            "version": int(clip["version"]),
            "contact_sheet": sheet_info,
            "message": f"Prévia e contact sheet sincronizados na v{clip['version']}.",
        }


def _serve_range_file(handler: BaseHTTPRequestHandler, file_path: Path, content_type: str = "video/mp4") -> None:
    size = file_path.stat().st_size
    range_hdr = handler.headers.get("Range")
    if range_hdr:
        m = re.match(r"bytes=(\d+)-(\d*)", range_hdr)
        if m:
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else size - 1
            end = min(end, size - 1)
            if start <= end < size:
                length = end - start + 1
                handler.send_response(HTTPStatus.PARTIAL_CONTENT)
                handler.send_header("Content-Type", content_type)
                handler.send_header("Accept-Ranges", "bytes")
                handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                handler.send_header("Content-Length", str(length))
                handler.end_headers()
                with file_path.open("rb") as f:
                    f.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = f.read(min(65536, remaining))
                        if not chunk:
                            break
                        handler.wfile.write(chunk)
                        remaining -= len(chunk)
                return
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Content-Length", str(size))
    handler.end_headers()
    with file_path.open("rb") as f:
        while chunk := f.read(65536):
            handler.wfile.write(chunk)


class ReviewPanelHandler(BaseHTTPRequestHandler):
    service: ReviewPanelService
    renderer: BatchRenderer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _send_bytes(self, body: bytes, content_type: str, code: int = 200) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if content_type.startswith("text/html"):
            # O HTML aponta para os bundles com hash: sem cache, um panel:build novo aparece no F5.
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in {"/", "/index.html"}:
            panel_dir = self.service.resolve_panel_dir()
            if panel_dir is not None:
                self._send_bytes((panel_dir / "index.html").read_bytes(), "text/html; charset=utf-8")
                return
            path = "/legacy"
        if path.startswith("/panel/"):
            rel = unquote(path.removeprefix("/panel/"))
            panel_dir = self.service.resolve_panel_dir()
            target = (panel_dir / rel).resolve() if panel_dir else None
            if target is None or not _safe_rel(target, panel_dir) or not target.is_file():
                self.send_error(404)
                return
            self._send_bytes(target.read_bytes(), MIME_BY_EXT.get(target.suffix.lower(), "application/octet-stream"))
            return
        if path in {"/legacy", "/legacy/"}:
            assets_dir = self.service.resolve_assets_dir()
            if assets_dir is not None:
                self._send_bytes((assets_dir / "index.html").read_bytes(), "text/html; charset=utf-8")
            else:
                self._send_bytes(REVIEW_PANEL_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return

        if path.startswith("/assets/"):
            rel = unquote(path.removeprefix("/assets/"))
            assets_dir = self.service.resolve_assets_dir()
            if assets_dir is None:
                self.send_error(404)
                return
            target = (assets_dir / rel).resolve()
            if not _safe_rel(target, assets_dir) or not target.is_file():
                self.send_error(404)
                return
            ctype = MIME_BY_EXT.get(target.suffix.lower(), "application/octet-stream")
            self._send_bytes(target.read_bytes(), ctype)
            return

        if path.startswith("/fonts/"):
            rel = unquote(path.removeprefix("/fonts/"))
            fonts_dir = self.service.resolve_fonts_dir()
            if fonts_dir is None:
                self.send_error(404)
                return
            target = (fonts_dir / rel).resolve()
            if not _safe_rel(target, fonts_dir) or not target.is_file():
                self.send_error(404)
                return
            ctype = MIME_BY_EXT.get(target.suffix.lower(), "application/octet-stream")
            self._send_bytes(target.read_bytes(), ctype)
            return

        if path == "/api/fonts":
            self._send_json(200, {"fonts": clip_editor.list_fonts()})
            return

        if path == "/api/fonts/google":
            from . import fonts as fontlib

            q = (parse_qs(urlparse(self.path).query).get("q") or [""])[0]
            self._send_json(200, {"families": fontlib.search(q, 40)})
            return

        if path == "/api/batch":
            try:
                self._send_json(200, build_batch(self.service, self.renderer))
            except Exception as err:
                self._send_json(500, {"error": str(err)})
            return

        if path == "/api/soundtracks" or path.startswith(("/api/soundtrack-wave/", "/soundtracks/", "/_trabalho/trilhas/")):
            # Trilha sonora (escolha manual no painel): biblioteca da máquina, waveform e áudio com Range.
            from . import soundtracks as st_lib
            try:
                if path == "/api/soundtracks":
                    self._send_json(200, {"tracks": st_lib.list_tracks(),
                                          "folders": [d.as_posix() for d in st_lib.library_dirs()]})
                    return
                rel = unquote(path.split("/", 2)[2]) if path.startswith("/soundtracks/") else ""
                if path.startswith("/api/soundtrack-wave/"):
                    ref = unquote(path.removeprefix("/api/soundtrack-wave/"))
                    if ref.startswith("_trabalho/"):
                        self._send_json(200, st_lib.job_waveform(self.service.job_dir, ref))
                    else:
                        self._send_json(200, st_lib.waveform(st_lib.resolve(ref)))
                    return
                if path.startswith("/soundtracks/"):
                    target = st_lib.resolve(rel)
                else:
                    target = st_lib._job_file(self.service.job_dir, unquote(path.lstrip("/")))
                _serve_range_file(self, target, st_lib.MIME.get(target.suffix.lower(), "audio/mpeg"))
            except ValueError as err:
                self._send_json(404, {"error": str(err)})
            except Exception as err:  # noqa: BLE001
                self._send_json(400, {"error": str(err)[:300]})
            return

        if path.startswith(("/api/clip-", "/proxy/", "/api/visual-scope/")):
            kind, _, cid = path.lstrip("/").rpartition("/")
            cid = unquote(cid)
            job = self.service.job_dir
            try:
                if kind == "proxy":
                    entry = {m["clip_id"]: m for m in load_proxy_manifest(job)}.get(cid)
                    target = (work(job, "proxies") / entry["proxy_filename"]) if entry else None
                    if target is None or not target.is_file():
                        self.send_error(404)
                        return
                    _serve_range_file(self, target, "video/mp4")
                elif kind == "api/clip-props":
                    self._send_json(200, clip_editor.player_props(job, cid))
                elif kind == "api/clip-words":
                    self._send_json(200, clip_editor.clip_words(job, cid))
                elif kind == "api/visual-scope":
                    self._send_json(200, clip_editor.visual_scope(job, cid))
                elif kind == "api/clip-wave":
                    self._send_json(200, clip_editor.waveform(job, cid))
                else:
                    self.send_error(404)
            except Exception as err:
                self._send_json(400, {"error": str(err)})
            return

        if path == "/api/render-status":
            self._send_json(200, self.renderer.status())
            return
        if path == "/api/clean-info":
            from .clean import plan as clean_plan
            info = clean_plan(self.service.job_dir, keep_history=True, workspace=self.service.workspace)
            self._send_json(200, {"bytes": info["bytes"], "human": info["human"],
                                  "running": bool(self.renderer.status().get("running"))})
            return

        if path.startswith("/clip-preview/"):
            cid = unquote(path.removeprefix("/clip-preview/"))
            target = self.service.resolve_clip_preview(cid)
            if target is None:
                self.send_error(404)
                return
            _serve_range_file(self, target, "video/mp4")
            return

        if path == "/api/state":
            try:
                self._send_json(200, self.service.get_state())
            except Exception as err:
                self._send_json(500, {"error": str(err)})
            return

        active_cid = self.service.get_active_clip_id()
        active_pdir = self.service.preview_root / active_cid if active_cid else None

        if path == "/gen/waveform.json":
            if not active_pdir:
                self.send_error(404)
                return
            wave_file = active_pdir / "waveform.json"
            cut_file = active_pdir / "cut.mp4"
            stale_wave = True
            if wave_file.is_file():
                try:
                    w_obj = json.loads(wave_file.read_text(encoding="utf-8-sig"))
                    stale_wave = (w_obj.get("mtime") != cut_file.stat().st_mtime) or ("max" not in w_obj)
                except Exception:
                    stale_wave = True
            if cut_file.is_file() and stale_wave:
                gen_waveform(cut_file, wave_file)
            if not wave_file.is_file():
                self._send_json(200, {"peaksPerSec": 100, "max": [], "min": [], "peaks": [], "duration": 0})
                return
            self._send_bytes(wave_file.read_bytes(), "application/json; charset=utf-8")
            return

        if path in {"/gen/thumbs/meta.json", "/gen/thumbs/manifest.json"}:
            if not active_pdir:
                self._send_json(200, {"count": 0, "every": 2.0})
                return
            thumbs_dir = active_pdir / "thumbs"
            man_file = thumbs_dir / "manifest.json"
            cut_file = active_pdir / "cut.mp4"
            if cut_file.is_file() and (
                not man_file.is_file() or json.loads(man_file.read_text(encoding="utf-8-sig")).get("mtime") != cut_file.stat().st_mtime
            ):
                gen_thumbs(cut_file, thumbs_dir)
            if not man_file.is_file():
                self._send_json(200, {"count": 0, "every": 2.0})
                return
            self._send_bytes(man_file.read_bytes(), "application/json; charset=utf-8")
            return

        if path.startswith("/gen/thumbs/"):
            if not active_pdir:
                self.send_error(404)
                return
            rel = unquote(path.removeprefix("/gen/thumbs/"))
            thumbs_dir = (active_pdir / "thumbs").resolve()
            target = (thumbs_dir / rel).resolve()
            if not _safe_rel(target, thumbs_dir) or not target.is_file():
                self.send_error(404)
                return
            self._send_bytes(target.read_bytes(), MIME_BY_EXT.get(target.suffix.lower(), "image/jpeg"))
            return

        if path == "/final" or path.startswith("/final/"):
            if not active_cid:
                self.send_error(404)
                return
            final_file = self.service.resolve_final_video(active_cid)
            if not final_file or not final_file.is_file():
                self.send_error(404)
                return
            _serve_range_file(self, final_file, "video/mp4")
            return

        if path.startswith("/media/"):
            arg = unquote(path.removeprefix("/media/"))
            manifest = {m["clip_id"]: m for m in load_proxy_manifest(self.service.job_dir)}
            p_info = manifest.get(arg)
            if p_info:
                proxy_file = work(self.service.job_dir, "proxies") / p_info["proxy_filename"]
                if not proxy_file.is_file():
                    self.send_error(404)
                    return
                _serve_range_file(self, proxy_file, "video/mp4")
                return
            search_roots = [r for r in (active_pdir, self.service.job_dir) if r is not None]
            for root_dir in search_roots:
                target = (root_dir / arg).resolve()
                if _safe_rel(target, root_dir) and target.is_file():
                    ctype = MIME_BY_EXT.get(target.suffix.lower(), "application/octet-stream")
                    if target.suffix.lower() in {".mp4", ".wav", ".mp3"}:
                        _serve_range_file(self, target, ctype)
                    else:
                        self._send_bytes(target.read_bytes(), ctype)
                    return
            self.send_error(404)
            return

        if path.startswith("/_trabalho/imagens/") or path.startswith("/imagens/"):
            # Imagens da tela dividida (staticFile na prévia ao vivo).
            rel = unquote(path.split("imagens/", 1)[1])
            root = work(self.service.job_dir, "imagens")
            target = (root / rel).resolve()
            if not _safe_rel(target, root) or not target.is_file():
                self.send_error(404)
                return
            self._send_bytes(target.read_bytes(), MIME_BY_EXT.get(target.suffix.lower(), "image/jpeg"))
            return

        if path.startswith("/sfx/"):
            clip_id = unquote(path.removeprefix("/sfx/"))
            sfx_file = (work(self.service.job_dir, "sfx") / f"{clip_id}.wav").resolve()
            if not _safe_rel(sfx_file, work(self.service.job_dir, "sfx")) or not sfx_file.is_file():
                # Efeitos da biblioteca (public/sfx/*.mp3) usados pela composição via staticFile.
                pub = self.service.workspace / "public" / "sfx"
                if not pub.is_dir():
                    pub = Path(__file__).resolve().parent.parent / "public" / "sfx"
                lib = (pub / clip_id).resolve()
                if _safe_rel(lib, pub) and lib.is_file():
                    _serve_range_file(self, lib, MIME_BY_EXT.get(lib.suffix.lower(), "audio/mpeg"))
                    return
                self.send_error(404)
                return
            _serve_range_file(self, sfx_file, "audio/wav")
            return

        if path.startswith("/contact-sheets/"):
            rel = unquote(path.removeprefix("/contact-sheets/"))
            target = (work(self.service.job_dir, "contact-sheets") / rel).resolve()
            if not _safe_rel(target, work(self.service.job_dir, "contact-sheets")) or not target.is_file():
                self.send_error(404)
                return
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/render-thumb":
            target = work(self.service.job_dir, "render/render-thumb.jpg")
            if not target.is_file():
                self.send_error(404)
                return
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if path.startswith("/job-files/"):
            # Só entrega/ e _trabalho/ (MP4/capas dos renders); nunca o estado da raiz do job.
            rel = unquote(path.removeprefix("/job-files/"))
            target = (self.service.job_dir / rel).resolve()
            roots = (delivery(self.service.job_dir), work(self.service.job_dir))
            if not any(_safe_rel(target, r) for r in roots) or not target.is_file():
                self.send_error(404)
                return
            ctype = {".mp4": "video/mp4", ".jpg": "image/jpeg", ".png": "image/png"}.get(target.suffix.lower())
            if ctype == "video/mp4":
                _serve_range_file(self, target, ctype)
            elif ctype:
                data = target.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_error(404)
            return

        if path.startswith("/samples/"):
            rel = unquote(path.removeprefix("/samples/"))
            target = (work(self.service.job_dir, "review-samples") / rel).resolve()
            if not _safe_rel(target, work(self.service.job_dir, "review-samples")) or not target.is_file():
                self.send_error(404)
                return
            if target.suffix == ".mp4":
                _serve_range_file(self, target, "video/mp4")
            else:
                data = target.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            return

        self.send_error(404)

    def _clip_edit(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Ajustes do painel novo: gravam no plano/edl e devolvem as props e palavras atualizadas."""
        job = self.service.job_dir
        cid = str(payload.get("id") or "")
        ce = clip_editor
        if action in ("undo", "redo"):
            res = ce.history_step(job, cid, redo=action == "redo")
            return {**res, "props": ce.player_props(job, cid), "words": ce.clip_words(job, cid),
                    "history": ce.history_counts(job, cid)}
        labels = {"edges": "bordas", "silences": "pausas", "span": "trecho", "emphasis": "ênfase", "hook": "hook",
                  "cover": "capa", "style": "estilo", "textstyle": "texto", "visual-all": "visual em todos",
                  "joins": "emenda", "zoom": "zoom", "word": "correção de palavra", "zoomseg": "ênfase", "gap": "ajuste de pausa", "phrase": "frase em destaque", "hide": "palavra oculta", "framing": "quem aparece",
                  "image": "imagem", "image-edit": "imagem", "transitions": "transições", "transition-mark": "transição", "soundtrack": "trilha", "split": "divisão de bloco", "transition-boundary": "transição da emenda"}
        snaps = None
        if action in labels:
            targets = [cid]
            if action == "visual-all":
                targets += [c["id"] for c in ce.visual_scope(job, cid).get("change", []) if c["id"] != cid]
            snaps = ce.history_record(job, targets, labels[action])
        res = self._clip_apply(action, cid, payload)
        if snaps:
            ce.history_commit(job, snaps)
        return {**res, "props": ce.player_props(job, cid), "words": ce.clip_words(job, cid),
                "history": ce.history_counts(job, cid)}

    def _clip_apply(self, action: str, cid: str, payload: dict[str, Any]) -> dict[str, Any]:
        job = self.service.job_dir
        ce = clip_editor
        if action == "edges":
            res = ce.set_edges(job, cid, payload.get("start"), payload.get("end"))
        elif action == "silences":
            mk = payload.get("min_keep_ms")
            res = ce.set_silences(job, cid, bool(payload.get("enabled")), float(payload.get("min_pause_ms") or 450),
                                  None if mk is None else float(mk))
        elif action == "span" and payload.get("spans"):
            remove = bool(payload.get("remove"))
            for sp in sorted(payload["spans"], key=lambda x: float(x["start"])):
                res = ce.toggle_span(job, cid, float(sp["start"]), float(sp["end"]), remove)
        elif action == "span":
            res = ce.toggle_span(job, cid, float(payload["start"]), float(payload["end"]), bool(payload.get("remove")))
        elif action == "emphasis":
            if payload.get("words"):
                on = payload.get("on")
                res = ce.set_emphasis(job, cid, [(int(w["seg"]), int(w["wi"])) for w in payload["words"]],
                                      None if on is None else bool(on))
            else:
                res = ce.toggle_emphasis(job, cid, int(payload["seg"]), int(payload["wi"]))
        elif action == "hook":
            res = ce.set_hook(job, cid, payload.get("lines"), payload.get("accentLine"), payload.get("label"))
        elif action == "cover":
            res = ce.set_cover(job, cid, int(payload.get("frame") or 0))
        elif action == "style":
            res = ce.set_style(job, cid, payload)
        elif action == "textstyle":
            res = ce.set_text_style(job, cid, dict(payload.get("textStyle") or {}))
        elif action == "visual-all":
            res = ce.apply_visual_all(job, cid)
        elif action == "joins":
            res = ce.set_joins(job, cid, str(payload.get("mode") or "none"), float(payload.get("ms") or 0))
        elif action == "framing":
            res = ce.set_framing(job, cid, str(payload.get("side") or ""), payload.get("at"))
        elif action == "word":
            res = ce.fix_word(job, cid, int(payload["seg"]), int(payload["wi"]), str(payload.get("text", "")))
        elif action == "hide":
            res = ce.hide_words(job, cid, [(int(x["seg"]), int(x["wi"])) for x in payload.get("words") or []],
                                bool(payload.get("hidden", True)))
        elif action == "zoom":
            res = ce.set_zoom(job, cid, dict(payload.get("zoom") or {}))
        elif action == "zoomseg" and payload.get("spans"):
            on = payload.get("on")
            res = ce.mark_zoom_segments(job, cid, [(float(x["start"]), float(x["end"])) for x in payload["spans"]],
                                        None if on is None else bool(on))
        elif action == "zoomseg":
            on = payload.get("on")
            res = ce.toggle_zoom_segment(job, cid, float(payload["start"]), float(payload["end"]),
                                         None if on is None else bool(on), payload.get("override"))
        elif action == "phrase":
            on = payload.get("on")
            res = ce.mark_phrases(job, cid, [(float(x["start"]), float(x["end"])) for x in payload.get("spans") or []],
                                  None if on is None else bool(on))
        elif action == "gap":
            res = ce.trim_gap(job, cid, float(payload["start"]), float(payload["end"]),
                              float(payload["new_start"]), float(payload["new_end"]))
        elif action == "reopen":
            if self.renderer.status().get("running"):
                raise ValueError("Há um render rodando. Espere terminar ou cancele antes de reabrir um corte.")
            res = ce.reopen_clip(job, cid)
        elif action == "image":
            res = ce.add_image(job, cid, payload)
        elif action == "image-edit":
            res = ce.update_image(job, cid, str(payload.get("image") or ""), payload)
        elif action == "transitions":
            res = ce.set_transitions(job, cid, dict(payload.get("transitions") or {}))
        elif action == "soundtrack":
            res = ce.set_soundtrack(job, cid, dict(payload.get("soundtrack") or {}))
        elif action == "transition-mark":
            res = ce.mark_transition(job, cid, float(payload.get("at") or 0.0), payload.get("effect"),
                                     bool(payload.get("remove")))
        elif action == "transition-boundary":
            res = ce.set_boundary_transition(job, cid, float(payload["at"]), dict(payload.get("choice") or {}))
        elif action == "split":
            res = ce.set_split(job, cid, float(payload["at"]), bool(payload.get("remove")))
        elif action == "visual-default":
            res = {"ok": True, "preset": str(ce.save_project_default(job, cid))}
        else:
            raise ValueError(f"Ajuste desconhecido: {action}")
        return res

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            payload = self._read_json_body()
            if path.startswith("/api/clip/"):
                self._send_json(200, self._clip_edit(path.removeprefix("/api/clip/"), payload))
                return
            if path == "/api/images/search":
                self._send_json(200, clip_editor.search_images(self.service.job_dir, str(payload.get("query") or ""),
                                                               payload.get("sources") or None,
                                                               int(payload.get("count") or 8)))
                return
            if path == "/api/fonts/google":
                from . import fonts as fontlib

                rel = fontlib.download(str(payload["family"]), int(payload.get("weight") or 400),
                                       bool(payload.get("italic")))
                self._send_json(200, {"path": rel, "fonts": clip_editor.list_fonts()})
                return
            if path == "/api/request-change":
                cid = str(payload.get("id") or payload.get("clip_id") or "")
                self._send_json(200, request_change(self.service, cid, str(payload.get("note") or "")))
                return
            if path == "/api/discard":
                cid = str(payload.get("id") or payload.get("clip_id") or "")
                self._send_json(200, discard_clip(self.service, cid, undo=bool(payload.get("undo"))))
                return
            if path == "/api/render-approved":
                self._send_json(200, self.renderer.start())
                return
            if path in ("/api/settings-export", "/api/settings-inspect", "/api/settings-import"):
                from . import settings_transfer as st
                job = self.service.job_dir
                if path == "/api/settings-export":
                    self._send_json(200, st.export_settings(job, payload.get("parts"), payload.get("clips")))
                elif path == "/api/settings-inspect":
                    self._send_json(200, st.inspect_settings(job, str(payload.get("code") or ""), payload.get("parts")))
                else:
                    if self.renderer.status().get("running"):
                        self._send_json(409, {"error": "Há um render rodando. Espere terminar para importar."})
                        return
                    self._send_json(200, st.import_settings(
                        job, str(payload.get("code") or ""), visual=bool(payload.get("visual", True)),
                        clips=bool(payload.get("clips", True)), visual_all=bool(payload.get("visual_all")),
                        parts=payload.get("parts"), only=payload.get("only")))
                return
            if path == "/api/clean":
                if self.renderer.status().get("running"):
                    self._send_json(409, {"error": "Há um render rodando. Cancele ou espere terminar."})
                    return
                from .clean import clean as clean_job
                res = clean_job(self.service.job_dir, keep_history=True, workspace=self.service.workspace)
                self._send_json(200, {"freed": res["human"], "failed": res["failed"]})
                return
            if path == "/api/render-cancel":
                self._send_json(200, self.renderer.cancel())
                return
            if path == "/api/open-folder":
                folder = self.renderer.delivery_dir()
                folder.mkdir(parents=True, exist_ok=True)
                if os.name == "nt":
                    os.startfile(str(folder))  # type: ignore[attr-defined]
                else:
                    subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)])
                self._send_json(200, {"ok": True, "path": str(folder)})
                return
            if path == "/api/save":
                self._send_json(200, self.service.save_nle_payload(payload))
                return
            if path == "/api/select-clip":
                cid = str(payload.get("clip_id") or payload.get("clipId") or "")
                self._send_json(200, self.service.select_clip(cid))
                return
            if path == "/api/apply-nle":
                self._send_json(200, self.service.apply_nle(payload))
                return
            if path == "/api/apply-style":
                self._send_json(200, self.service.apply_style(payload))
                return
            if path == "/api/auto-split":
                self._send_json(200, self.service.auto_split(payload))
                return
            if path == "/api/approve-clip":
                self._send_json(200, self.service.approve_clip(payload))
                return
            if path == "/api/add-visual-asset":
                self._send_json(200, self.service.add_visual_asset(payload))
                return
            if path == "/api/remove-visual-asset":
                self._send_json(200, self.service.remove_visual_asset(payload))
                return
            if path == "/api/search-media":
                self._send_json(200, self.service.search_media(payload))
                return
            if path == "/api/prepare-nle":
                cid = str(payload.get("clip_id") or payload.get("clipId") or self.service.get_active_clip_id())
                st = prepare_nle_session(
                    self.service.job_dir,
                    cid,
                    snap=bool(payload.get("snap", True)),
                    auto_split=bool(payload.get("auto_split", False)),
                )
                self._send_json(200, {"ok": True, "clip_id": cid, "state": st})
                return
            if path == "/api/render-fase2":
                cid = str(payload.get("clip_id") or payload.get("clipId") or self.service.get_active_clip_id())
                res = render_fase2_mp4(self.service.job_dir, cid, workspace=self.service.workspace)
                self._send_json(200, res)
                return
            if path == "/api/draft":
                self._send_json(200, self.service.save_draft(payload))
                return
            if path == "/api/apply":
                code, result = self.service.apply_adjustment(payload)
                self._send_json(code, result)
                return
            if path == "/api/refresh-preview":
                cid = str(payload["clipId"])
                self._send_json(200, self.service.refresh_preview(cid, render_sheet=bool(payload.get("renderSheet", True))))
                return
            if path == "/api/generate-samples":
                cid = str(payload["clipId"])
                res = generate_clip_style_samples(self.service.job_dir, cid, workspace=self.service.workspace)
                self._send_json(200, {"status": "ok", "samples": res, "message": "Amostras Remotion atualizadas."})
                return
            self.send_error(404)
        except Exception as err:
            self._send_json(400, {"status": "error", "error": str(err)})


def create_review_server(
    job_dir: Path | str,
    *,
    workspace: Path | str = ".",
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    """Instancia o servidor HTTP local do painel de revisão visual."""
    service = ReviewPanelService(job_dir, workspace=workspace)

    class BoundHandler(ReviewPanelHandler):
        pass

    BoundHandler.service = service
    BoundHandler.renderer = BatchRenderer(service)
    return ThreadingHTTPServer((host, port), BoundHandler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Servidor Web local para revisão visual por lote (B2).")
    parser.add_argument("--job-dir", required=True, type=Path)
    parser.add_argument("--workspace", type=Path, default=Path("."))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--prepare-samples", action="store_true", help="Gera contact sheets e amostras Remotion antes de abrir o servidor.")
    parser.add_argument("--prepare-nle", action="store_true", help="Prepara cut.mp4, waveform e filmstrip dos cortes antes de abrir o servidor.")
    args = parser.parse_args(argv)

    plan_file = Path(args.job_dir) / "edit-plan.json"
    if plan_file.is_file():
        plan = read_json(plan_file)
        if args.prepare_nle:
            for clip in plan.get("clips", []):
                if clip.get("curation_status") == "passed":
                    prepare_nle_session(args.job_dir, clip["id"])
        if args.prepare_samples:
            for clip in plan.get("clips", []):
                if clip.get("curation_status") == "passed":
                    generate_contact_sheet(args.job_dir, clip["id"], workspace=args.workspace)
                    generate_clip_style_samples(args.job_dir, clip["id"], workspace=args.workspace)

    server = create_review_server(args.job_dir, workspace=args.workspace, host=args.host, port=args.port)
    print(f"ClipForge Review Panel ativo em http://{args.host}:{server.server_address[1]}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
