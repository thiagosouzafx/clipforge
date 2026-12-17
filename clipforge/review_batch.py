"""Visão de lote do painel de revisão (Fase 1): estado consolidado, pedidos de ajuste, descarte e render."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import json
import os
import subprocess
import sys
import threading
from typing import Any

from .jobpaths import delivery, dir_size, work
from .clip_editor import _invalidate_approval, history_counts, is_dressed, load_edl, load_meta, zoom_of
from . import transitions as transitions_mod
from .joins import joins_of
from .nle_session import style_from_presentation
from .gatekeeper import editorial_digest
from .runtime import operation_lock, read_json, write_json

ADJUST_FILE = "ajustes-pedidos.json"

CAPTION_OPTIONS = [
    {"id": "karaoke", "name": "Karaokê", "sample": "caption:karaoke-rise"},
    {"id": "stacked", "name": "Empilhado", "sample": "caption:stacked"},
    {"id": "scatter", "name": "Disperso", "sample": "caption:scatter"},
    {"id": "simples", "name": "Simples", "sample": "caption:widescreen-clean"},
    {"id": "serifada", "name": "Serifada", "sample": "caption:editorial-spotlight"},
    {"id": "none", "name": "Sem legenda", "sample": None},
]
HEADLINE_OPTIONS = [
    {"id": "outline", "name": "Contorno", "sample": "hook:podcast"},
    {"id": "card", "name": "Cartão", "sample": "hook:impacto"},
    {"id": "realce", "name": "Realce", "sample": "hook:editorial"},
    {"id": "misto", "name": "Misto", "sample": "hook:minimal"},
    {"id": "none", "name": "Sem hook", "sample": None},
]
VOICE_LABEL = {"reporter": "Repórter", "narrador": "Narrador", "provocador": "Provocador"}


def _images_out(job: Path, clip: dict[str, Any]) -> list[dict[str, Any]]:
    """Imagens da tela dividida com o tempo no corte editado (para a lista do painel)."""
    segs = (clip.get("presentation") or {}).get("imageSegments") or []
    if not segs:
        return []
    try:
        ranges = load_edl(job, clip)["ranges"]
    except Exception:  # noqa: BLE001 - corte sem edl ainda
        return []
    out = []
    for seg in segs:
        sp = transitions_mod.span_to_out(ranges, float(seg["sourceStart"]), float(seg["sourceEnd"]))
        out.append({**seg, "start": sp[0] if sp else None, "end": sp[1] if sp else None})
    return out


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def load_adjustments(job: Path) -> dict[str, Any]:
    path = job / ADJUST_FILE
    if not path.is_file():
        return {"requests": []}
    data = read_json(path)
    data.setdefault("requests", [])
    return data


def pending_adjustments(job: Path, plan: dict[str, Any] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Pedidos ainda abertos por corte. Um pedido fecha com status 'resolved' ou quando a versão do corte avança."""
    plan_obj = plan if plan is not None else (read_json(job / "edit-plan.json") if (job / "edit-plan.json").is_file() else {"clips": []})
    versions = {c["id"]: int(c.get("version", 1)) for c in plan_obj.get("clips", []) if c.get("status") != "withdrawn"}
    out: dict[str, list[dict[str, Any]]] = {}
    for req in load_adjustments(job)["requests"]:
        cid = req.get("clip_id")
        if req.get("status", "pending") != "pending" or cid not in versions:
            continue
        if int(req.get("clip_version", versions[cid])) < versions[cid]:
            continue
        out.setdefault(cid, []).append(req)
    return out


def _voice(clip: dict[str, Any], proposals: dict[str, Any]) -> str | None:
    hl = clip.get("highlight") or {}
    if hl.get("voice"):
        return hl["voice"]
    start, end = float(clip["source_start_seconds"]), float(clip["source_end_seconds"])
    # Sem highlight gravado no plano: vale o trecho principal proposto por cada autor de destaque.
    for voice in VOICE_LABEL:
        rng = (proposals.get(voice) or {}).get("principal")
        if isinstance(rng, list) and len(rng) == 2 and min(end, rng[1]) - max(start, rng[0]) > 0.5 * (rng[1] - rng[0]):
            return voice
    return None


def consolidated_status(clip: dict[str, Any], pending: dict[str, list], edited: bool = False) -> str:
    if clip.get("status") == "withdrawn":
        # Rejeitado pela curadoria (B/C) fica visível e assistível: quem decide se vai é o usuário.
        return "rejeitado" if clip.get("curation_status") == "rejected" else "descartado"
    if clip.get("render_status") == "passed":
        return "renderizado"
    if clip.get("human_decision") == "approved":
        return "aprovado"
    if clip["id"] in pending:
        return "ajuste_pedido"
    if edited:
        return "editado"
    return "pendente"


def build_batch(service: Any, renderer: "BatchRenderer | None" = None) -> dict[str, Any]:
    job: Path = service.job_dir
    plan = read_json(service.plan_path)
    pending = pending_adjustments(job, plan)
    proposals_file = job / "highlights-proposals.json"
    proposals = read_json(proposals_file) if proposals_file.is_file() else {}

    clips_out = []
    for clip in plan.get("clips", []):
        cid, ver = clip["id"], int(clip["version"])
        reviews = []
        for r in clip.get("reviews") or []:
            notes = r.get("notes") or []
            reviews.append({"role": r.get("role"), "status": r.get("status"), "note": notes[0] if notes else ""})

        samples: dict[str, str] = {}
        samples_manifest = work(job, "review-samples") / f"{cid}-v{ver}" / "samples.json"
        if samples_manifest.is_file():
            for row in read_json(samples_manifest).get("items", []):
                samples[f"{row['kind']}:{row['id']}"] = f"/samples/{cid}-v{ver}/{row['file']}"

        final = service.resolve_final_video(cid, plan=plan)
        cut = work(job, "preview") / cid / "cut.mp4"
        preview_kind = "final" if final else ("cut" if cut.is_file() else None)
        pres = clip.get("presentation") or {}
        hook_lines = (pres.get("openingHook") or {}).get("lines") or []
        voice = _voice(clip, proposals)
        meta = load_meta(job, cid)

        clips_out.append({
            "id": cid,
            "version": ver,
            "title": clip.get("title", cid),
            "start": float(clip["source_start_seconds"]),
            "end": float(clip["source_end_seconds"]),
            "duration": float(clip.get("duration_seconds") or 0),
            "hook": clip.get("hook", ""),
            "hook_lines": hook_lines,
            "hook_accent_line": (pres.get("openingHook") or {}).get("accentLine"),
            "hook_label": (pres.get("openingHook") or {}).get("label"),
            "cover_frame": pres.get("coverFrame"),
            "central_idea": clip.get("central_idea", ""),
            "ending": clip.get("ending", ""),
            "voice": voice,
            "voice_label": VOICE_LABEL.get(voice or "", None),
            "reviews": reviews,
            "status": consolidated_status(clip, pending, bool(meta.get("edited_at"))),
            "dressed": is_dressed(job, clip),
            "edited_after_approval": bool(meta.get("edited_after_approval")),
            "adjust_notes": [r.get("note", "") for r in pending.get(cid, [])],
            "preview": {"url": f"/clip-preview/{cid}" if preview_kind else None, "kind": preview_kind},
            "style": style_from_presentation(clip),
            "text_style": (clip.get("presentation") or {}).get("textStyle") or {},
            "history": history_counts(job, cid),
            "zoom": zoom_of(clip),
            "zoom_segments": (clip.get("presentation") or {}).get("zoomSegments") or [],
            "joins": joins_of(clip.get("presentation")),
            "images": _images_out(job, clip),
            "transitions": transitions_mod.config_of(clip),
            "soundtrack": (clip.get("presentation") or {}).get("soundtrack"),
            "style_options": {
                "captions": [{**o, "image": samples.get(o["sample"] or "")} for o in CAPTION_OPTIONS],
                "headlines": [{**o, "image": samples.get(o["sample"] or "")} for o in HEADLINE_OPTIONS] if hook_lines else [],
            },
        })

    active = [c for c in clips_out if c["status"] not in ("descartado", "rejeitado")]
    counts = {k: sum(c["status"] == k for c in clips_out)
              for k in ("pendente", "editado", "aprovado", "ajuste_pedido", "descartado", "rejeitado", "renderizado")}
    return {
        "project_id": plan.get("project_id"),
        "job": job.name,
        "clips": clips_out,
        "progress": {
            "total": len(active),
            "approved": counts["aprovado"] + counts["renderizado"],
            **counts,
        },
        "render": renderer.status() if renderer else None,
    }


def request_change(service: Any, clip_id: str, note: str) -> dict[str, Any]:
    note = (note or "").strip()
    if not note:
        raise ValueError("A nota do ajuste está vazia.")
    job: Path = service.job_dir
    with operation_lock((job / ADJUST_FILE).with_suffix(".lock")):
        plan = read_json(service.plan_path)
        clip = next((c for c in plan.get("clips", []) if c["id"] == clip_id), None)
        if clip is None:
            raise ValueError(f"Corte '{clip_id}' ausente.")
        data = load_adjustments(job)
        data["requests"].append({
            "clip_id": clip_id,
            "clip_version": int(clip["version"]),
            "note": note,
            "range": [clip["source_start_seconds"], clip["source_end_seconds"]],
            "status": "pending",
            "created_at": _now(),
        })
        write_json(job / ADJUST_FILE, data)
    return {"ok": True, "clip_id": clip_id, "status": "ajuste_pedido"}


def discard_clip(service: Any, clip_id: str, *, undo: bool = False) -> dict[str, Any]:
    with operation_lock(service.plan_path.with_suffix(".lock")):
        plan = read_json(service.plan_path)
        clip = next((c for c in plan.get("clips", []) if c["id"] == clip_id), None)
        if clip is None:
            raise ValueError(f"Corte '{clip_id}' ausente.")
        if undo:
            clip.pop("status", None)
            # Restoring an older proposal must not occupy a second slot for the
            # same author voice. Keep the restored content as an ordinary clip.
            highlight = clip.get("highlight") or {}
            conflict = highlight and any(
                other["id"] != clip_id
                and other.get("status") != "withdrawn"
                and other.get("curation_status") != "rejected"
                and (other.get("highlight") or {}).get("voice") == highlight.get("voice")
                for other in plan.get("clips", [])
            )
            if conflict:
                clip.pop("highlight")
                _invalidate_approval(clip)
                clip["human_editorial_approval"] = {
                    "version": int(clip.get("editorial_version", clip.get("version", 1))),
                    "editorial_sha256": editorial_digest(plan, clip),
                    "notes": ("Restaurado pelo usuário como corte comum; origem: destaque "
                              f"{highlight['voice']} de {highlight.get('creator_id', '?')}."),
                }
            if clip.get("curation_status") == "rejected":
                # O usuário trouxe de volta um corte que a curadoria rejeitou: a decisão editorial é dele.
                # Volta para a revisão só para o criativo (hook, ênfases, capa, copy); B/C não votam de novo.
                clip["curation_status"] = "in_review"
                clip.setdefault("human_editorial_approval", {
                    "version": int(clip.get("editorial_version", clip.get("version", 1))),
                    "editorial_sha256": editorial_digest(plan, clip),
                    "notes": "Trazido de volta pelo usuário no painel (a curadoria tinha rejeitado).",
                })
        else:
            clip["status"] = "withdrawn"
        write_json(service.plan_path, plan)
    return {"ok": True, "clip_id": clip_id, "status": "pendente" if undo else "descartado"}


class BatchRenderer:
    """Roda `production produce-shortform` dos aprovados em segundo plano e expõe o progresso."""

    def __init__(self, service: Any) -> None:
        self.service = service
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._clips: list[str] = []
        self._started: str | None = None
        self._finished: str | None = None
        self._code: int | None = None
        self._cancelled = False
        self.log_path = work(service.job_dir, "render/render-approved.log")

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return self.status()
            plan = read_json(self.service.plan_path)
            approved = [c for c in plan.get("clips", [])
                        if c.get("status") != "withdrawn" and c.get("human_decision") == "approved"]
            self._clips = [c["id"] for c in approved if c.get("render_status") != "passed"]
            if not self._clips:
                # "Tentar de novo" depois de uma falha só na montagem da entrega: tudo está no cache, então refaz
                # a pasta entrega/ em segundos sem renderizar nada.
                self._clips = [c["id"] for c in approved if c.get("render_status") == "passed"]
            if not self._clips:
                raise ValueError("Nenhum corte aprovado aguardando render.")
            from .production import validate_highlights
            validate_highlights(plan.get("clips", []))  # mesmo portão do render: falha aqui, legível, antes de começar
            cmd = [sys.executable, "-m", "clipforge.production", "produce-shortform",
                   "--job-dir", str(self.service.job_dir), "--workspace", str(self.service.workspace)]
            for cid in self._clips:
                cmd += ["--clip", cid]
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            work(self.service.job_dir, "render/render-progress.json").unlink(missing_ok=True)
            work(self.service.job_dir, "render/render-thumb.jpg").unlink(missing_ok=True)
            self._cancelled = False
            log = self.log_path.open("a", encoding="utf-8")
            log.write(f"\n[{_now()}] $ {' '.join(cmd)}\n")
            log.flush()
            self._proc = subprocess.Popen(cmd, cwd=str(self.service.workspace), stdout=log, stderr=subprocess.STDOUT,
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                          | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                                          start_new_session=os.name != "nt")
            self._started, self._finished, self._code = _now(), None, None
            threading.Thread(target=self._wait, args=(self._proc, log), daemon=True).start()
        return self.status()

    def _wait(self, proc: subprocess.Popen, log: Any) -> None:
        code = proc.wait()
        log.close()
        with self._lock:
            self._code, self._finished = code, _now()

    def cancel(self) -> dict[str, Any]:
        """Cancela o lote: encerra a árvore inteira (python, node/Remotion, Chromium, ffmpeg). Cortes já prontos ficam."""
        with self._lock:
            proc = self._proc
            if not proc or proc.poll() is not None:
                return self.status()
            self._cancelled = True
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
            else:
                import signal
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                except Exception:
                    proc.terminate()
        try:
            proc.wait(timeout=20)
        except Exception:
            pass
        job = self.service.job_dir
        work(job, "render/render-thumb.jpg").unlink(missing_ok=True)
        lock = self.service.workspace / "public" / ".clipforge-production.lock"
        lock.unlink(missing_ok=True)
        # Arquivos parciais do corte interrompido (o visual/áudio técnico sem MP4 final).
        st = job / "production-state.json"
        if st.is_file():
            try:
                state = read_json(st)
                for cid, row in (state.get("clips") or {}).items():
                    if row.get("status") == "rendering":
                        tech = Path(row.get("artifact", "")).parent
                        key = row.get("key")
                        if key and tech.is_dir():
                            for f in tech.glob(f"{key}-*"):
                                f.unlink(missing_ok=True)
                        row["status"] = "cancelled"
                write_json(st, state)
            except Exception:
                pass
        prog = work(job, "render/render-progress.json")
        if prog.is_file():
            try:
                data = read_json(prog)
                data.update(stage="cancelado", finished=True)
                write_json(prog, data)
            except Exception:
                pass
        return self.status()

    def outputs(self) -> list[dict[str, Any]]:
        plan = read_json(self.service.plan_path) if self.service.plan_path.is_file() else {"clips": []}
        out = []
        for c in plan.get("clips", []):
            rp = c.get("render_path")
            if c.get("render_status") == "passed" and rp and Path(rp).is_file():
                try:
                    rel = Path(rp).resolve().relative_to(self.service.job_dir.resolve()).as_posix()
                except ValueError:
                    continue
                out.append({"id": c["id"], "title": c.get("title", c["id"]), "url": f"/job-files/{rel}", "path": rp})
        return out

    def delivery_dir(self) -> Path:
        return delivery(self.service.job_dir)

    def work_size(self) -> int:
        return dir_size(work(self.service.job_dir))

    def status(self) -> dict[str, Any]:
        running = bool(self._proc and self._proc.poll() is None)
        rows: dict[str, Any] = {}
        state_file = self.service.job_dir / "production-state.json"
        if state_file.is_file():
            try:
                rows = read_json(state_file).get("clips", {})
            except Exception:
                rows = {}
        plan = read_json(self.service.plan_path) if self.service.plan_path.is_file() else {"clips": []}
        done_ids = {c["id"] for c in plan.get("clips", []) if c.get("render_status") == "passed"}
        clips = self._clips
        return {
            "running": running,
            "started_at": self._started,
            "finished_at": self._finished,
            "returncode": self._code,
            "total": len(clips),
            "done": sum(cid in done_ids for cid in clips),
            "failed": [cid for cid in clips if (rows.get(cid) or {}).get("status") == "failed"],
            "current": next((cid for cid in clips if (rows.get(cid) or {}).get("status") == "rendering"), None),
            "cancelled": self._cancelled,
            "progress": self._progress(),
            "outputs": self.outputs(),
            "delivery_dir": str(self.delivery_dir()),
            "error": self._last_error() if not running and self._code not in (None, 0) and not self._cancelled else None,
            "clip_errors": {cid: (rows.get(cid) or {}).get("error") for cid in clips
                            if (rows.get(cid) or {}).get("status") == "failed" and (rows.get(cid) or {}).get("error")},
        }

    def _last_error(self) -> str | None:
        """Motivo da falha em 1 linha, tirado do fim do log (o JSON {"error": ...} da produção ou a última linha)."""
        try:
            lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
        except OSError:
            return None
        for ln in reversed(lines):
            ln = ln.strip()
            if ln.startswith("{") and '"error"' in ln:
                try:
                    data = json.loads(ln)
                except ValueError:
                    continue
                if data.get("error"):
                    return str(data["error"])[:300]
                failed = [c for c in data.get("clips") or [] if c.get("status") == "failed"]
                if failed:
                    n = len(failed)
                    return f"{n} corte{'s' if n > 1 else ''} falhou{'aram' if n > 1 else ''}; o motivo de cada um está abaixo."
        tail = [ln.strip() for ln in lines if ln.strip() and not ln.startswith("[")]
        return tail[-1][:300] if tail else None

    def _progress(self) -> dict[str, Any] | None:
        f = work(self.service.job_dir, "render/render-progress.json")
        try:
            return read_json(f) if f.is_file() else None
        except Exception:
            return None
