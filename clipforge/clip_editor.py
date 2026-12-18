"""Edição de cortes sem renderizar MP4: "dress" automático e ajustes do painel de revisão.

O estado editável de um corte é o edit-plan.json (presentation) mais o preview/<id>/edl.json
(intervalos já sem silêncios). Daqui saem as legendas, o edit-data e as props da prévia ao vivo;
o cut.mp4 só é montado na hora do render (production.produce_shortform_batch), a partir do mesmo edl.json.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import re
from pathlib import Path
import sys
import threading
import time
from typing import Any

import yaml

from .jobpaths import work
from .caption_director import export_shortform_caption_data, extract_output_words_from_clip
from .gatekeeper import Gatekeeper, editorial_digest, calculate_approval_snapshot
from .nle_session import (
    _transition_points,
    HOOK_MODEL_TO_SHORTFORM,
    SHORTFORM_TO_CLIPFORGE_CAP,
    SHORTFORM_TO_HOOK_MODEL,
    _merge_manual_visuals,
    _resolve_clip_ranges,
    build_shortform_edit_data,
    gen_waveform,
    style_from_presentation,
)
from .runtime import operation_lock, read_json, write_json
from .scene_framing import framing_props, remap_scenes
from . import joins as joins_mod
from . import pauses
from .speech_regions import snap_range_to_speech
from .studio import generate_single_proxy, load_proxy_manifest, save_proxy_manifest

REPO = Path(__file__).resolve().parent.parent
PRESETS_DIR = REPO / "presets"
DEFAULT_PRESET = "ivp-culto"
META_FILE = "edit-meta.json"
FPS = 30
PROXY_HEADROOM = 12.0  # folga do proxy para estender bordas sem regerar
WORKERS = 3


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# --------------------------------------------------------------------------- preset

def load_preset(job: Path, name: str | None = None) -> dict[str, Any]:
    """Preset do canal: o nome vem do argumento, do dress.json do job ou do padrão."""
    dress_file = job / "dress.json"
    if name is None and dress_file.is_file():
        name = read_json(dress_file).get("preset")
    name = name or DEFAULT_PRESET
    path = PRESETS_DIR / f"{name}.yaml"
    if not path.is_file():
        raise ValueError(f"Preset '{name}' ausente em {PRESETS_DIR}.")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:  # fontes do Google que o preset usa e substitutas das comerciais que faltam neste PC
        from . import fonts as fontlib

        fontlib.prepare(fontlib.look_fonts(data), preset=data)
    except Exception as err:
        print(f"[fontes] {err}", file=sys.stderr)
    panel = data.pop("panel", None) or {}
    if panel.get("style"):
        st = dict(data.get("style") or {})
        st.update({k: v for k, v in panel["style"].items() if k != "elements"})
        st["elements"] = {**(st.get("elements") or {}), **(panel["style"].get("elements") or {})}
        data["style"] = st
    if panel.get("text"):
        data["text"] = panel["text"]
    if "label" in panel:
        data["hook"] = {**(data.get("hook") or {}), "label": panel["label"]}
    for k in ("zoom", "joins", "transitions"):
        if panel.get(k):
            data[k] = {**(data.get(k) or {}), **panel[k]}
    data["name"] = name
    return data


def silence_settings(meta: dict[str, Any], preset: dict[str, Any]) -> tuple[bool, float]:
    sil = meta.get("silences") or preset.get("silences") or {}
    return bool(sil.get("enabled", True)), max(0.15, float(sil.get("min_pause_ms", 500)) / 1000.0)


def min_keep_setting(meta: dict[str, Any], preset: dict[str, Any]) -> float:
    """Trecho mínimo entre cortes (s). Cortes sem o valor salvo continuam sem filtro (0) até alguém mexer."""
    sil = meta.get("silences") or {}
    if "min_keep_ms" in sil:
        return max(0.0, float(sil["min_keep_ms"]) / 1000.0)
    if meta.get("silences"):
        return 0.0
    return max(0.0, float((preset.get("silences") or {}).get("min_keep_ms", 0)) / 1000.0)


# --------------------------------------------------------------------------- paths/state

def _plan_path(job: Path) -> Path:
    return job / "edit-plan.json"


def _clip(plan: dict[str, Any], cid: str) -> dict[str, Any]:
    clip = next((c for c in plan.get("clips", []) if c["id"] == cid), None)
    if clip is None:
        raise ValueError(f"Corte '{cid}' ausente.")
    return clip


def source_path(job: Path, plan: dict[str, Any]) -> Path:
    raw = Path((plan.get("source") or {}).get("path", ""))
    return raw if raw.is_absolute() else (job / raw).resolve()


def preview_dir(job: Path, cid: str) -> Path:
    return work(job, "preview") / cid


def load_meta(job: Path, cid: str) -> dict[str, Any]:
    f = preview_dir(job, cid) / META_FILE
    return read_json(f) if f.is_file() else {}


def save_meta(job: Path, cid: str, meta: dict[str, Any]) -> None:
    write_json(preview_dir(job, cid) / META_FILE, meta)


def load_edl(job: Path, clip: dict[str, Any]) -> dict[str, Any]:
    f = preview_dir(job, clip["id"]) / "edl.json"
    if f.is_file():
        return read_json(f)
    return {"fps": FPS, "ranges": _resolve_clip_ranges(clip)}


def _transcript(job: Path, cid: str | None = None) -> dict[str, Any]:
    from .nle_session import load_transcript

    return load_transcript(job, cid)


# --------------------------------------------------------------------------- ranges

def compute_ranges(
    src: Path,
    start: float,
    end: float,
    *,
    silences: bool,
    min_pause: float,
    beat: str,
    words: list[tuple[float, float]] | None = None,
    params: dict[str, float] | None = None,
    min_keep: float = 0.0,
    stats: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Intervalos do corte. Com silêncios ligados, a energia do áudio decide onde há pausa (limiar
    adaptativo ao corte) e remove quase toda a pausa, deixando só uma folga curta; as palavras
    protegem o miolo. Desligado, só faz snap acústico nas bordas externas."""
    base = [{"source": "main", "start": float(start), "end": float(end), "beat": beat}]
    if not (src.is_file() and src.stat().st_size > 1024):
        return base
    if silences:
        try:
            db = pauses.envelope_db(src, float(start), float(end))
        except Exception:
            db = None
        if db is not None and db.size:
            prm = params or {}
            cuts = pauses.plan_cuts(db, float(start), float(end), min_pause=min_pause, words=words or [],
                                    pad_before=prm.get("pad_before", pauses.PAD_BEFORE),
                                    pad_after=prm.get("pad_after", pauses.PAD_AFTER),
                                    frac=prm.get("frac", pauses.THRESHOLD_FRAC))
            out = [dict(r) for r in base]
            for a, b in cuts:
                out = subtract_span(out, a, b)
            out = [{"source": "main", "start": round(float(r["start"]), 3), "end": round(float(r["end"]), 3), "beat": beat}
                   for r in out]
            out = protect_words(out or base, words or [], float(start), float(end), beat)
            # Emenda que tiraria menos que MIN_JOIN não vale o pulo na imagem: junta os vizinhos.
            merged: list[dict[str, Any]] = []
            for r in out:
                if merged and float(r["start"]) - float(merged[-1]["end"]) < pauses.MIN_JOIN:
                    merged[-1] = {**merged[-1], "end": r["end"]}
                else:
                    merged.append(dict(r))
            prm = params or {}
            min_removal = max(pauses.MIN_JOIN, min_pause - prm.get("pad_before", pauses.PAD_BEFORE)
                              - prm.get("pad_after", pauses.PAD_AFTER))
            kept, ignored = pauses.filter_tiny([(float(r["start"]), float(r["end"])) for r in merged], words,
                                               min_removal=min_removal, min_keep=min_keep)
            if stats is not None:
                stats.update(ignored=ignored, removed=max(0, len(kept) - 1))
            return [{"source": "main", "start": a, "end": b, "beat": beat} for a, b in kept]
    out = []
    try:
        sp = snap_range_to_speech(src, float(start), float(end))
        s0, s1 = (sp["start"], sp["end"]) if sp["end"] - sp["start"] >= 0.4 else (float(start), float(end))
    except Exception:
        s0, s1 = float(start), float(end)
    out.append({"source": "main", "start": round(s0, 3), "end": round(max(s0 + 0.25, s1), 3), "beat": beat})
    return protect_words(out, words or [], float(start), float(end), beat)


WORD_PRE = pauses.PAD_BEFORE   # folga antes do miolo da palavra quando ela precisa ser devolvida
WORD_POST = pauses.PAD_AFTER   # folga depois do miolo


def word_spans(job: Path, start: float, end: float) -> list[tuple[float, float]]:
    """Palavras da transcrição (tempo de fonte) dentro de [start, end]."""
    out = []
    for seg in _transcript(job).get("segments", []):
        for w in seg.get("words") or []:
            ws = float(w.get("source_start", w["start"]))
            we = float(w.get("source_end", w["end"]))
            if we > start and ws < end:
                out.append((ws, we))
    return out


def eaten_words(ranges: list[dict[str, Any]], words: list[tuple[float, float]], start: float, end: float,
                skip: list[list[float]] | None = None) -> list[tuple[float, float]]:
    """Palavras cujo núcleo não está inteiro dentro dos trechos mantidos (fora de cortes à mão)."""
    bad = []
    for ws, we in words:
        a, b = pauses.word_core(ws, we)
        a, b = max(start, a), min(end, b)
        if b - a <= 0.005:
            continue
        if any(x <= (a + b) / 2 <= y for x, y in (skip or [])):
            continue
        if not any(float(r["start"]) <= a + 0.01 and b - 0.01 <= float(r["end"]) for r in ranges):
            bad.append((ws, we))
    return bad


def protect_words(ranges: list[dict[str, Any]], words: list[tuple[float, float]], start: float, end: float,
                  beat: str, skip: list[list[float]] | None = None) -> list[dict[str, Any]]:
    """A remoção de silêncio nunca come o miolo de uma palavra (as bordas vêm da energia, não do ASR)."""
    for ws, we in eaten_words(ranges, words, start, end, skip):
        ca, cb = pauses.word_core(ws, we)
        ranges = add_span(ranges, max(start, ca - WORD_PRE), min(end, cb + WORD_POST), beat)
    return ranges


def subtract_span(ranges: list[dict[str, Any]], a: float, b: float) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in ranges:
        s, e = float(r["start"]), float(r["end"])
        if b <= s or a >= e:
            out.append(r)
            continue
        if a - s >= 0.12:
            out.append({**r, "start": s, "end": round(a, 3)})
        if e - b >= 0.12:
            out.append({**r, "start": round(b, 3), "end": e})
    return out


def add_span(ranges: list[dict[str, Any]], a: float, b: float, beat: str) -> list[dict[str, Any]]:
    items = sorted([(float(r["start"]), float(r["end"])) for r in ranges] + [(a, b)])
    merged: list[list[float]] = []
    for s, e in items:
        if merged and s <= merged[-1][1] + 0.02:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [{"source": "main", "start": round(s, 3), "end": round(e, 3), "beat": beat} for s, e in merged]


SPLIT_MIN = 0.2  # cada lado de uma divisão manual fica com pelo menos isto (s)


def split_at(ranges: list[dict[str, Any]], t: float) -> list[dict[str, Any]]:
    """Divide o bloco que contém t (tempo de fonte) em dois blocos colados: nada sai do corte."""
    out: list[dict[str, Any]] = []
    for r in ranges:
        s, e = float(r["start"]), float(r["end"])
        if s + SPLIT_MIN - 1e-6 <= t <= e - SPLIT_MIN + 1e-6:
            out += [{**r, "start": s, "end": t}, {**r, "start": t, "end": e}]
        else:
            out.append(r)
    return out


def merge_at(ranges: list[dict[str, Any]], t: float) -> list[dict[str, Any]]:
    """Desfaz a divisão em t: junta os dois blocos colados que se encontram ali."""
    out: list[dict[str, Any]] = []
    for r in ranges:
        if out and abs(float(out[-1]["end"]) - t) < 0.02 and abs(float(r["start"]) - float(out[-1]["end"])) < 2e-3:
            out[-1] = {**out[-1], "end": r["end"]}
        else:
            out.append(dict(r))
    return out


def _cover(ranges: list[dict[str, Any]]) -> list[tuple[float, float]]:
    """O que o corte mostra (blocos colados viram um): duas listas iguais = mesmo conteúdo, só divisões mudaram."""
    out: list[list[float]] = []
    for r in sorted(ranges, key=lambda r: float(r["start"])):
        s, e = float(r["start"]), float(r["end"])
        if out and abs(s - out[-1][1]) < 2e-3:
            out[-1][1] = e
        else:
            out.append([s, e])
    return [(round(s, 3), round(e, 3)) for s, e in out]


def set_split(job: Path, cid: str, at: float, remove: bool = False) -> dict[str, Any]:
    """Divisão manual de bloco na timeline (tecla S no painel), em tempo de fonte.

    Cria dois blocos colados sem tirar nada: cada um aceita ênfase/zoom, enquadramento e transição próprios, e a
    divisão conta como emenda. Tirar (remove) junta os blocos de novo. Fica em presentation.splits e sobrevive a
    recalcular pausas, mexer nas bordas e restaurar trechos. Ajuste técnico: não tira a aprovação."""
    clip = _clip(read_json(_plan_path(job)), cid)
    ranges = load_edl(job, clip)["ranges"]
    splits = [float(x) for x in (clip.get("presentation") or {}).get("splits") or []]
    t = _frame(float(at))
    if remove:
        splits = [x for x in splits if abs(x - t) > 0.02]
        merged = merge_at(ranges, t)
        if len(merged) == len(ranges) and len(splits) == len((clip.get("presentation") or {}).get("splits") or []):
            raise ValueError("Não há divisão neste ponto.")
        ranges = merged
    else:
        if not any(float(r["start"]) + SPLIT_MIN <= t <= float(r["end"]) - SPLIT_MIN for r in ranges):
            raise ValueError("Divida dentro de um bloco, a pelo menos 0,2 s das pontas.")
        splits = sorted({round(x, 6) for x in splits + [t]})
        ranges = split_at(ranges, t)
    return save_clip(job, cid, ranges=ranges, presentation={"splits": splits or None})


def timeline(ranges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """jcut_timeline sem J-cut (vídeo e áudio juntos), usado na prévia e nos zoomCuts."""
    out, cursor = [], 0.0
    for r in ranges:
        dur = float(r["end"]) - float(r["start"])
        out.append({"beat": r.get("beat"), "source": r.get("source", "main"),
                    "video_start_in_output": round(cursor, 6), "video_duration": round(dur, 6),
                    "audio_start_in_output": round(cursor, 6), "audio_duration": round(dur, 6)})
        cursor += dur
    return out


# --------------------------------------------------------------------------- write

@contextmanager
def _wait_lock(path: Path, timeout: float = 30.0):
    """operation_lock falha na hora se ocupado; aqui esperamos a vez (dress em paralelo, cliques do painel)."""
    deadline = time.time() + timeout
    while True:
        cm = operation_lock(path)
        try:
            cm.__enter__()
            break
        except ValueError:
            if time.time() > deadline:
                raise
            time.sleep(0.1)
    try:
        yield
    finally:
        cm.__exit__(None, None, None)

def _frame(t: float) -> float:
    return round(round(float(t) * FPS) / FPS, 6)


# Ajustes só de imagem: não mudam o que é falado, as bordas nem as palavras. Com eles a aprovação do usuário
# continua valendo; só o render fica por refazer. Qualquer outra chave (hook, ênfases, estilo de edição, palavras,
# trechos) derruba a aprovação, como antes.
TECHNICAL_KEYS = frozenset({"textStyle", "zoom", "shortformStyle", "framingLocks", "coverFrame", "captionPreset",
                            "joins", "scenes", "staticCameraX", "transitions", "imageSegments",
                            "soundtrack", "splits"})


def technical_only(ranges: Any, presentation: dict[str, Any] | None, fields: dict[str, Any] | None) -> bool:
    return ranges is None and not fields and bool(presentation) and set(presentation) <= TECHNICAL_KEYS


def _keep_approval(plan: dict[str, Any], clip: dict[str, Any]) -> bool:
    """Ajuste técnico num corte aprovado: a decisão fica, o render volta a pendente e a impressão da aprovação é
    recalculada para o conteúdo novo (o portão do render confere essa impressão)."""
    if clip.get("human_decision") != "approved":
        return False
    clip["render_status"] = "not_started"
    for k in ("render_path", "preview_path"):
        clip.pop(k, None)
    clip["human_approval_version"] = clip["version"]
    clip.pop("approval_snapshot_sha256", None)
    clip["approval_snapshot_sha256"] = calculate_approval_snapshot(plan, clip)
    return True


def _invalidate_approval(clip: dict[str, Any]) -> bool:
    was = clip.get("human_decision") == "approved"
    clip["human_decision"] = "pending"
    clip["render_status"] = "not_started"
    for k in ("render_path", "preview_path", "human_approval_version", "approval_snapshot_sha256"):
        clip.pop(k, None)
    return was


def rebuild_derived(job: Path, plan: dict[str, Any], clip: dict[str, Any], edl: dict[str, Any]) -> dict[str, Any]:
    """Regrava legendas, cues e edit-data do corte a partir do plano e do edl (sem tocar em vídeo)."""
    pdir = preview_dir(job, clip["id"])
    pdir.mkdir(parents=True, exist_ok=True)
    pres = clip.get("presentation") or {}
    emphasis = pres.get("emphasisWords") or []
    transcript = _transcript(job, clip["id"])
    export_shortform_caption_data(transcript, edl, pdir, emphasis_words=emphasis)
    words = extract_output_words_from_clip(transcript, edl, emphasis_words=emphasis)
    style = style_from_presentation(clip)
    edl_tl = {**edl, "jcut_timeline": edl.get("jcut_timeline") or timeline(edl["ranges"])}
    prev_file = pdir / "edit-data.json"
    prev = read_json(prev_file) if prev_file.is_file() else {}
    edit = _merge_manual_visuals(build_shortform_edit_data(clip, edl_tl, words, style, fps=int(edl.get("fps") or FPS)), prev)
    write_json(prev_file, edit)
    return edit


def _full_reviews(clip: dict[str, Any]) -> bool:
    """A curadoria completa (A, B e C passaram na primeira rodada cega) sustenta o corte sem decisão humana."""
    ok = {r.get("role") for r in clip.get("reviews") or [] if r.get("status") == "passa" and r.get("blind_first_round")}
    return {"A", "B", "C"} <= ok


def _refresh_editorial_approval(plan: dict[str, Any], clip: dict[str, Any], note: str) -> None:
    """Borda nova = conteúdo editorial novo. Com a curadoria completa, a decisão humana antiga só sai (a curadoria
    continua valendo). Sem ela (corte trazido de volta ou de autor de destaque), a decisão humana é o que sustenta
    o corte: quem mudou a borda no painel foi o próprio usuário, então ela passa a valer para o conteúdo atual.
    A aprovação para render (human_decision) é invalidada à parte, como em qualquer edição."""
    human = clip.get("human_editorial_approval")
    if not human or human.get("editorial_sha256") == editorial_digest(plan, clip):
        return
    if _full_reviews(clip):
        for k in ("human_editorial_approval", "editorial_sha256", "editorial_version"):
            clip.pop(k, None)
        return
    clip["human_editorial_approval"] = {
        **human,
        "version": int(clip.get("editorial_version", clip.get("version", 1))),
        "editorial_sha256": editorial_digest(plan, clip),
        "notes": note,
    }
    if clip.get("editorial_sha256") is not None:
        clip["editorial_sha256"] = clip["human_editorial_approval"]["editorial_sha256"]


def save_clip(
    job: Path,
    cid: str,
    *,
    ranges: list[dict[str, Any]] | None = None,
    presentation: dict[str, Any] | None = None,
    meta_update: dict[str, Any] | None = None,
    user_edit: bool = True,
    fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Grava um ajuste: plano + edl + derivados. Um ajuste do usuário invalida a aprovação, como no Studio."""
    plan_path = _plan_path(job)
    with _wait_lock(plan_path.with_suffix(".lock")):
        plan = read_json(plan_path)
        clip = _clip(plan, cid)
        pres = dict(clip.get("presentation") or {})
        if presentation:
            pres.update(presentation)
            pres = {k: v for k, v in pres.items() if v is not None}  # None apaga a chave
        edl = load_edl(job, clip)
        edl_before = edl
        same_cover = False
        if ranges is not None:
            if not ranges:
                raise ValueError("O corte precisa manter ao menos um trecho.")
            # Divisões manuais (presentation.splits) valem sobre qualquer recálculo dos trechos.
            for t in pres.get("splits") or []:
                ranges = split_at(ranges, _frame(float(t)))
            # Alinha ao frame de 30 fps: a produção monta o master por fatias e exige 30/1 exato.
            ranges = sorted(
                ({**r, "start": _frame(r["start"]), "end": _frame(r["end"])} for r in ranges),
                key=lambda r: r["start"],
            )
            ranges = [r for r in ranges if r["end"] - r["start"] >= 2 / FPS]
            if pres.get("splits"):
                # Divisão que caiu num trecho removido ou na ponta some (volta se o trecho voltar só pelo desfazer).
                cuts = {round(float(r["end"]), 3) for a, r in zip(ranges[1:], ranges) if abs(a["start"] - r["end"]) < 1e-6}
                kept_splits = [t for t in pres["splits"] if round(_frame(float(t)), 3) in cuts]
                if kept_splits:
                    pres["splits"] = kept_splits
                else:
                    pres.pop("splits", None)
            same_cover = _cover(ranges) == _cover(edl.get("ranges") or [])
            edl = {
                "fps": int(edl.get("fps") or FPS),
                "sources": {"main": str(source_path(job, plan))},
                "grade": edl.get("grade", "auto"),
                # Sem J-cut no cut.mp4: a duração fica igual à soma dos sourceIntervals, que é o que a
                # produção valida (finishing.build_timeline_map), e igual à prévia ao vivo do painel.
                "jcut": False,
                "ranges": ranges,
                "total_duration_s": round(sum(float(r["end"]) - float(r["start"]) for r in ranges), 3),
            }
            old_intervals = pres.get("sourceIntervals") or [
                {"sourceStart": float(r["start"]), "sourceEnd": float(r["end"])} for r in edl_before.get("ranges") or []
            ]
            pres["sourceIntervals"] = [
                {"sourceStart": r["start"], "sourceEnd": r["end"], "jCutFrames": 0}
                for r in ranges
            ]
            if pres.get("scenes") and (presentation or {}).get("scenes") is None:
                # Planos são quadros de saída: mudou a edição, eles seguem o mesmo instante da fonte. Se não der
                # para remapear (já estavam fora de sincronia), saem e o corte volta ao enquadramento automático.
                remapped = remap_scenes(pres["scenes"], old_intervals, pres["sourceIntervals"])
                if remapped:
                    pres["scenes"] = remapped
                else:
                    pres.pop("scenes", None)
            if pres.get("emphasisWords"):
                pres["emphasisWords"] = [
                    e for e in pres["emphasisWords"]
                    if any(float(r["start"]) - 0.15 <= float(e.get("sourceStart", -1)) <= float(r["end"]) + 0.15 for r in ranges)
                ]
            clip["source_start_seconds"] = ranges[0]["start"]
            clip["source_end_seconds"] = ranges[-1]["end"]
            clip["duration_seconds"] = edl["total_duration_s"]
        _refresh_join_room(job, pres, ranges if ranges is not None else (edl.get("ranges") or []))
        clip["presentation"] = pres
        if fields:
            clip.update(fields)
        # Só divisões mudaram (mesmo conteúdo): conta como ajuste técnico, como zoom ou transição.
        kept = user_edit and technical_only(None if same_cover else ranges, presentation, fields) and _keep_approval(plan, clip)
        was_approved = _invalidate_approval(clip) if user_edit and not kept else False
        if ranges is not None:
            _refresh_editorial_approval(plan, clip, "Bordas ajustadas pelo usuário no painel.")
        Gatekeeper().validator.validate(plan)
        write_json(plan_path, plan)
        pdir = preview_dir(job, cid)
        pdir.mkdir(parents=True, exist_ok=True)
        if ranges is not None:
            write_json(pdir / "edl.json", edl)
        rebuild_derived(job, plan, clip, edl)
        meta = load_meta(job, cid)
        meta.update(meta_update or {})
        if user_edit:
            meta["edited_at"] = _now()
            meta["edited_after_approval"] = was_approved or bool(meta.get("edited_after_approval"))
        save_meta(job, cid, meta)
    return {"ok": True, "clip_id": cid, "was_approved": was_approved, **({"approval_kept": True} if kept else {})}


# --------------------------------------------------------------------------- reabrir corte renderizado

def _keep_version(job: Path, clip: dict[str, Any]) -> list[str]:
    """Copia o render atual (MP4 + capa) para entrega/versões anteriores/ como "NN - Título - versão K"."""
    import shutil
    from .delivery import delivery_filename
    from .jobpaths import VERSIONS_DIR, delivery

    src = Path(clip.get("render_path") or "")
    if not src.is_file():
        return []
    folder = delivery(job) / VERSIONS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    stem = Path(delivery_filename(clip)).stem
    k = 1
    while (folder / f"{stem} - versão {k}.mp4").exists():
        k += 1
    kept = []
    for f, ext in ((src, ".mp4"), (src.with_suffix(".png"), ".png")):
        if not f.is_file():
            continue
        target = folder / f"{stem} - versão {k}{ext}"
        try:
            import os
            os.link(f, target)
        except OSError:
            shutil.copy2(f, target)
        kept.append(target.name)
    return kept


def reopen_clip(job: Path, cid: str) -> dict[str, Any]:
    """Destrava um corte renderizado para editar de novo: guarda o render atual em entrega/versões anteriores/ e
    volta o corte para "editado" (precisa ser aprovado e renderizado de novo). Os ajustes ficam todos como estão."""
    plan_path = _plan_path(job)
    with _wait_lock(plan_path.with_suffix(".lock")):
        plan = read_json(plan_path)
        clip = _clip(plan, cid)
        if clip.get("render_status") != "passed":
            raise ValueError("Este corte não está renderizado: já dá para editar.")
        kept = _keep_version(job, clip)
        _invalidate_approval(clip)
        Gatekeeper().validator.validate(plan)
        write_json(plan_path, plan)
    meta = load_meta(job, cid)
    meta["edited_at"] = _now()
    meta["edited_after_approval"] = True
    save_meta(job, cid, meta)
    return {"ok": True, "clip_id": cid, "kept": kept}


# --------------------------------------------------------------------------- histórico (desfazer/refazer)

HISTORY_CAP = 50
_APPROVAL_KEYS = ("human_decision", "render_status", "render_path", "preview_path", "human_approval_version",
                  "approval_snapshot_sha256", "human_editorial_approval", "editorial_sha256", "editorial_version")
_META_VOLATILE = ("edited_at", "edited_after_approval")


def _hist_file(job: Path, cid: str, kind: str) -> Path:
    return work(job, "historico") / cid / f"{kind}.json"


def _hist_load(job: Path, cid: str, kind: str) -> list[dict[str, Any]]:
    f = _hist_file(job, cid, kind)
    try:
        return read_json(f) if f.is_file() else []
    except Exception:
        return []


def _hist_save(job: Path, cid: str, kind: str, items: list[dict[str, Any]]) -> None:
    f = _hist_file(job, cid, kind)
    f.parent.mkdir(parents=True, exist_ok=True)
    write_json(f, items[-HISTORY_CAP:])


def snapshot(job: Path, cid: str) -> dict[str, Any]:
    """Estado editável de um corte: entrada do plano, edl e meta."""
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    edl_f = preview_dir(job, cid) / "edl.json"
    return {"clip": json.loads(json.dumps(clip)), "edl": read_json(edl_f) if edl_f.is_file() else None,
            "meta": load_meta(job, cid)}


def _same_state(a: dict[str, Any], b: dict[str, Any]) -> bool:
    def norm(x: dict[str, Any]) -> Any:
        clip = {k: v for k, v in x["clip"].items() if k not in _APPROVAL_KEYS}
        meta = {k: v for k, v in (x.get("meta") or {}).items() if k not in _META_VOLATILE}
        return json.dumps([clip, x.get("edl"), meta], sort_keys=True)
    return norm(a) == norm(b)


def history_record(job: Path, cids: list[str], label: str) -> dict[str, dict[str, Any]]:
    """Antes de um ajuste: empilha o estado atual de cada corte afetado (um lote = um passo de desfazer)."""
    batch = f"{time.time():.6f}" if len(cids) > 1 else None
    snaps = {}
    for cid in cids:
        snap = {**snapshot(job, cid), "label": label, "batch": batch, "t": _now()}
        snaps[cid] = snap
    return snaps


def history_commit(job: Path, snaps: dict[str, dict[str, Any]]) -> None:
    """Depois do ajuste: grava só os passos que mudaram algo e limpa o refazer."""
    for cid, snap in snaps.items():
        try:
            now = snapshot(job, cid)
        except ValueError:
            continue
        if _same_state(snap, now):
            continue
        _hist_save(job, cid, "undo", _hist_load(job, cid, "undo") + [snap])
        _hist_save(job, cid, "redo", [])


def history_counts(job: Path, cid: str) -> dict[str, Any]:
    undo, redo = _hist_load(job, cid, "undo"), _hist_load(job, cid, "redo")
    return {"undo": len(undo), "redo": len(redo),
            "undoLabel": undo[-1].get("label") if undo else None, "redoLabel": redo[-1].get("label") if redo else None}


def _restore(job: Path, cid: str, snap: dict[str, Any]) -> None:
    plan_path = _plan_path(job)
    with _wait_lock(plan_path.with_suffix(".lock")):
        plan = read_json(plan_path)
        idx = next(i for i, c in enumerate(plan["clips"]) if c["id"] == cid)
        cur = plan["clips"][idx]
        new = json.loads(json.dumps(snap["clip"]))
        # Desfazer nunca devolve uma aprovação: decisão e render ficam como estão agora.
        for k in _APPROVAL_KEYS:
            new.pop(k, None)
            if k in cur:
                new[k] = cur[k]
        if new.get("human_decision") == "approved":
            _invalidate_approval(new)
        _refresh_editorial_approval(plan, new, "Bordas restauradas pelo usuário no painel (desfazer).")
        plan["clips"][idx] = new
        Gatekeeper().validator.validate(plan)
        write_json(plan_path, plan)
        pdir = preview_dir(job, cid)
        pdir.mkdir(parents=True, exist_ok=True)
        if snap.get("edl") is not None:
            write_json(pdir / "edl.json", snap["edl"])
        edl = load_edl(job, new)
        meta = dict(snap.get("meta") or {})
        meta["edited_at"] = _now()
        save_meta(job, cid, meta)
        rebuild_derived(job, plan, new, edl)


def history_step(job: Path, cid: str, redo: bool = False) -> dict[str, Any]:
    """Desfaz (ou refaz) o último ajuste do corte; um "aplicar a todos" volta inteiro, em todos os cortes."""
    src, dst = ("redo", "undo") if redo else ("undo", "redo")
    stack = _hist_load(job, cid, src)
    if not stack:
        raise ValueError("Nada para refazer." if redo else "Nada para desfazer.")
    top = stack[-1]
    targets = [cid]
    if top.get("batch"):
        plan = read_json(_plan_path(job))
        targets = [c["id"] for c in plan.get("clips", [])
                   if (_hist_load(job, c["id"], src) or [{}])[-1].get("batch") == top["batch"]]
    for t in targets:
        items = _hist_load(job, t, src)
        snap = items.pop()
        cur = {**snapshot(job, t), "label": snap.get("label"), "batch": snap.get("batch"), "t": _now()}
        _restore(job, t, snap)
        _hist_save(job, t, src, items)
        _hist_save(job, t, dst, _hist_load(job, t, dst) + [cur])
    return {"ok": True, "clip_id": cid, "clips": targets, "label": top.get("label")}


# --------------------------------------------------------------------------- dress

def _preset_style(preset: dict[str, Any]) -> dict[str, Any]:
    st = preset.get("style") or {}
    return {
        "edit": st.get("edit", "limpa"),
        "headline": st.get("headline", "realce"),
        "captions": st.get("captions", "karaoke"),
        "accent": st.get("accent", "#ff7713"),
        "elements": {k: bool(v) for k, v in (st.get("elements") or {}).items()},
        "note": "",
    }


_MANIFEST_LOCK = threading.Lock()


def ensure_proxy(
    job: Path, plan: dict[str, Any], clip: dict[str, Any], workspace: Path = REPO,
    start: float | None = None, end: float | None = None,
) -> dict[str, Any]:
    """Proxy leve (960x540, com folga) do trecho, no formato do proxies_manifest; expande quando a borda sai da folga."""
    cid = clip["id"]
    s = float(clip["source_start_seconds"] if start is None else start)
    e = float(clip["source_end_seconds"] if end is None else end)
    entry = {m["clip_id"]: m for m in load_proxy_manifest(job)}.get(cid)
    if entry and (work(job, "proxies") / entry["proxy_filename"]).is_file()             and float(entry["headroom_start"]) <= s and float(entry["headroom_end"]) >= e:
        return entry
    h0 = max(0.0, s - PROXY_HEADROOM)
    h1 = min(float((plan.get("source") or {}).get("duration_seconds") or e + PROXY_HEADROOM), e + PROXY_HEADROOM)
    name = f"{cid}-proxy.mp4"
    out = work(job, "proxies") / name
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.mp4")
    elapsed = generate_single_proxy(source_path(job, plan), tmp, h0, h1 - h0)
    tmp.replace(out)
    entry = {
        "clip_id": cid, "title": clip.get("title", cid),
        "nominal_start": s, "nominal_end": e, "nominal_duration": round(e - s, 2),
        "headroom_start": round(h0, 3), "headroom_end": round(h1, 3), "headroom_duration": round(h1 - h0, 2),
        "proxy_filename": name, "relative_url": f"proxies/{name}",
        "file_size_bytes": out.stat().st_size, "generation_seconds": round(elapsed, 2),
    }
    with _MANIFEST_LOCK:
        manifest = [m for m in load_proxy_manifest(job) if m["clip_id"] != cid] + [entry]
        save_proxy_manifest(job, manifest)
    return entry


def ensure_source_track(job: Path, cid: str, entry: dict[str, Any], start: float, end: float,
                        ranges: list[dict[str, Any]] | None = None, *, refresh: bool = True,
                        force: bool = False) -> None:
    """Enquadramento automático (rosto, trocas de câmera, quem fala no plano aberto) em tempo de fonte.

    Roda no proxy; o resultado fica em track-source.json e é remapeado para a saída (J/L-cut incluso) nas props.
    ranges: trechos que ficam no corte (o que saiu na edição não decide quem aparece). refresh=False mantém um
    enquadramento de motor antigo que já cobre o trecho (corte aprovado: o que o usuário viu é o que sai)."""
    from . import framing

    out = preview_dir(job, cid) / "track-source.json"
    if out.is_file() and not force:
        data = read_json(out)
        covers = data.get("start", 1e9) <= start and data.get("end", -1) >= end
        if covers and (data.get("engine") == framing.ENGINE or not refresh):
            return
    proxy = work(job, "proxies") / entry["proxy_filename"]
    h0 = float(entry["headroom_start"])
    a, b = max(start - 1.0, h0), min(end + 1.0, float(entry["headroom_end"]))
    speech = [(float(w.get("source_start", w["start"])) - h0, float(w.get("source_end", w["end"])) - h0)
              for seg in _transcript(job).get("segments", []) for w in seg.get("words") or []
              if float(w["end"]) >= a and float(w["start"]) <= b]
    keep = [(float(r["start"]) - h0, float(r["end"]) - h0) for r in ranges] if ranges else None
    res = framing.analyze(proxy, a - h0, b - h0, speech, keep=keep)
    (preview_dir(job, cid) / "track-error.json").unlink(missing_ok=True)
    write_json(out, {"engine": framing.ENGINE, "start": a, "end": b,
                     "keep": [[round(float(r["start"]), 3), round(float(r["end"]), 3)] for r in ranges or []],
                     "shots": [{**sh, "start": round(h0 + sh["start"], 3), "end": round(h0 + sh["end"], 3)} for sh in res["shots"]],
                     "points": [{"ts": round(h0 + p["t"], 3), **{k: v for k, v in p.items() if k != "t"}}
                                for p in res["points"]],
                     **({"voices": [[round(h0 + a, 3), round(h0 + b, 3), v] for a, b, v in res["voices"]]}
                        if res.get("voices") else {})})


def framing_failed(job: Path, cid: str, err: BaseException) -> None:
    """Enquadramento automático falhou: a prévia e o render seguem (câmera no centro), mas o painel e o `next`
    mostram o motivo. Antes isso só ia para o log do painel e ninguém via."""
    msg = f"{type(err).__name__}: {err}"
    print(f"[{cid}] enquadramento automático indisponível: {msg}", file=sys.stderr)
    try:
        write_json(preview_dir(job, cid) / "track-error.json", {"error": msg, "at": _now()})
    except OSError:
        pass


def framing_warning(job: Path, cid: str) -> str | None:
    """Aviso para o usuário quando o enquadramento automático do corte não rodou."""
    f = preview_dir(job, cid) / "track-error.json"
    if not f.is_file():
        return None
    try:
        err = read_json(f).get("error", "")
    except (OSError, ValueError):
        err = ""
    if "onnx" in err.lower() or "não encontrado" in err or "No such file" in err:
        hint = "rode `clipforge doctor` (falta o modelo de detecção)"
    else:
        hint = "rode `clipforge doctor`; se tudo estiver verde, use Avançado → Refazer enquadramento"
    return f"Enquadramento automático não rodou neste corte (câmera no centro): {err}. Para corrigir, {hint}."


def ensure_framing(job: Path, cid: str) -> None:
    """Garante o enquadramento automático atual para o corte (cortes vestidos antes da versão nova também)."""
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    if not (style_from_presentation(clip).get("elements") or {}).get("tracking"):
        return
    pres = clip.get("presentation") or {}
    if {"staticCameraX", "scenes"} & pres.keys():
        return  # enquadramento manual explícito manda
    ranges = load_edl(job, clip)["ranges"]
    entry = {m["clip_id"]: m for m in load_proxy_manifest(job)}.get(cid)
    if not entry or not (work(job, "proxies") / entry["proxy_filename"]).is_file():
        return
    try:
        ensure_source_track(job, cid, entry, min(float(r["start"]) for r in ranges), max(float(r["end"]) for r in ranges),
                            ranges, refresh=clip.get("human_decision") != "approved")
    except Exception as err:  # sem enquadramento a câmera fica no centro; não derruba prévia nem render
        framing_failed(job, cid, err)


def refresh_framing(job: Path, cid: str) -> dict[str, Any]:
    """Refaz o enquadramento automático do corte com o motor atual e o corte como está editado.

    Apaga o enquadramento antigo por quadro (scenes/staticCameraX) e o "Quem aparece" fixado. Não aprova nem
    renderiza: o corte fica para o usuário conferir no painel."""
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    ranges = load_edl(job, clip)["ranges"]
    entry = ensure_proxy(job, plan, clip, start=min(float(r["start"]) for r in ranges),
                         end=max(float(r["end"]) for r in ranges))
    ensure_source_track(job, cid, entry, min(float(r["start"]) for r in ranges), max(float(r["end"]) for r in ranges),
                        ranges, force=True)
    return save_clip(job, cid, presentation={"scenes": None, "staticCameraX": None, "framingLocks": None})


def dress_clip(job: Path, cid: str, preset: dict[str, Any], *, workspace: Path) -> dict[str, Any]:
    """Veste o corte com o padrão do canal: estilo, hook, silêncios removidos, legendas, proxy e tracking."""
    t0 = time.time()
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    pres = dict(clip.get("presentation") or {})
    meta = load_meta(job, cid)

    if not pres.get("shortformStyle"):
        style = _preset_style(preset)
        cap_map = {v: k for k, v in SHORTFORM_TO_CLIPFORGE_CAP.items()}
        if pres.get("captionPreset") in cap_map and pres.get("captionPreset") != "widescreen-clean":
            style["captions"] = cap_map[pres["captionPreset"]]
        pres["shortformStyle"] = style
    sf = pres["shortformStyle"]
    pres["captionPreset"] = SHORTFORM_TO_CLIPFORGE_CAP.get(sf["captions"], pres.get("captionPreset", "widescreen-clean"))
    hook = dict(pres.get("openingHook") or {})
    if hook.get("lines"):
        if (preset.get("hook") or {}).get("label"):
            hook.setdefault("label", preset["hook"]["label"])
        if sf.get("headline") != "none":
            hook["model"] = SHORTFORM_TO_HOOK_MODEL.get(sf["headline"], hook.get("model", "editorial"))
        pres["openingHook"] = hook

    for k in ("zoom", "joins"):
        if not pres.get(k) and isinstance(preset.get(k), dict):
            pres[k] = dict(preset[k])
    # Transições: só se o usuário salvou uma regra como padrão do projeto; sem isso o corte nasce seco ("Sem").
    if not pres.get("transitions") and isinstance(preset.get("transitions"), dict) and preset["transitions"]:
        pres["transitions"] = {**transition_rule(preset["transitions"]), "marks": []}
    if not pres.get("textStyle") and isinstance(preset.get("text"), dict):
        pres["textStyle"] = _merge_text_style({}, preset["text"])
    entry = ensure_proxy(job, plan, clip, workspace)
    silences, min_pause = silence_settings(meta, preset)
    min_keep = min_keep_setting(meta, preset)
    stats: dict[str, Any] = {}
    ranges = compute_ranges(
        source_path(job, plan),
        float(clip["source_start_seconds"]),
        float(clip["source_end_seconds"]),
        silences=silences,
        min_pause=min_pause,
        beat=clip.get("title", cid),
        words=word_spans(job, float(clip["source_start_seconds"]), float(clip["source_end_seconds"])),
        params=pauses.pause_params(preset),
        min_keep=min_keep,
        stats=stats,
    )
    if (sf.get("elements") or {}).get("tracking") and not ({"staticCameraX", "scenes"} & pres.keys()):
        try:
            ensure_source_track(job, cid, entry, ranges[0]["start"], ranges[-1]["end"], ranges, force=True)
        except Exception as err:  # enquadramento é opcional: sem ele a câmera fica no centro
            framing_failed(job, cid, err)
    save_clip(
        job,
        cid,
        ranges=ranges,
        presentation=pres,
        user_edit=False,
        meta_update={
            "preset": preset["name"],
            "dressed_at": _now(),
            "dressed_version": int(clip["version"]),
            "silences": {"enabled": silences, "min_pause_ms": round(min_pause * 1000),
                         "min_keep_ms": round(min_keep * 1000)},
            "silence_stats": stats,
            "outer": [float(clip["source_start_seconds"]), float(clip["source_end_seconds"])],
        },
    )
    return {"clip_id": cid, "takes": len(ranges), "seconds": round(time.time() - t0, 1),
            "duration": round(sum(r["end"] - r["start"] for r in ranges), 2)}


def bind_source_hash(job: Path) -> None:
    """Grava o hash da fonte antes de qualquer aprovação no painel.

    O primeiro render grava plan.source.sha256, e a fonte entra no editorial_digest: uma aprovação
    feita antes disso deixaria de valer no render. Fazendo aqui, a aprovação já nasce sobre a fonte com hash."""
    from .runtime import file_sha256

    plan_path = _plan_path(job)
    plan = read_json(plan_path)
    if (plan.get("source") or {}).get("sha256"):
        return
    digest_value = file_sha256(source_path(job, plan))
    with _wait_lock(plan_path.with_suffix(".lock")):
        plan = read_json(plan_path)
        plan["source"]["sha256"] = digest_value
        Gatekeeper().validator.validate(plan)
        write_json(plan_path, plan)


def is_dressed(job: Path, clip: dict[str, Any]) -> bool:
    meta = load_meta(job, clip["id"])
    return meta.get("dressed_version") == int(clip.get("version", 1)) and (preview_dir(job, clip["id"]) / "edl.json").is_file()


def dress_job(job: Path, *, preset_name: str | None = None, workspace: Path = REPO, force: bool = False) -> dict[str, Any]:
    job = Path(job).resolve()
    preset = load_preset(job, preset_name)
    plan = read_json(_plan_path(job))
    t0 = time.time()
    todo = [
        c["id"] for c in plan.get("clips", [])
        # Rejeitados pela curadoria também são vestidos: o usuário assiste no painel e decide se trazem de volta.
        if ((c.get("status") != "withdrawn" and c.get("curation_status") == "passed") or c.get("curation_status") == "rejected")
        and c.get("human_decision") != "approved"  # nunca mexe num corte já aprovado
        and (force or not is_dressed(job, c))
    ]
    done: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for res in pool.map(lambda cid: dress_clip(job, cid, preset, workspace=workspace), todo):
            done.append(res)
            print(json.dumps(res, ensure_ascii=False), flush=True)
    if todo:
        bind_source_hash(job)
    summary = {"preset": preset["name"], "at": _now(), "seconds": round(time.time() - t0, 1), "clips": done}
    write_json(job / "dress.json", summary)
    return summary


# --------------------------------------------------------------------------- panel edits

def set_edges(job: Path, cid: str, start: float | None, end: float | None) -> dict[str, Any]:
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    meta = load_meta(job, cid)
    silences, min_pause = silence_settings(meta, load_preset(job))
    edl = load_edl(job, clip)
    s = float(start) if start is not None else float(edl["ranges"][0]["start"])
    e = float(end) if end is not None else float(edl["ranges"][-1]["end"])
    if e - s < 1.0:
        raise ValueError("O fim precisa vir depois do início.")
    ensure_proxy(job, plan, clip, start=s, end=e)
    stats: dict[str, Any] = {}
    ranges = compute_ranges(source_path(job, plan), s, e, silences=silences, min_pause=min_pause, beat=clip.get("title", cid),
                            words=word_spans(job, s, e), params=pauses.pause_params(load_preset(job)),
                            min_keep=min_keep_setting(meta, load_preset(job)), stats=stats)
    ranges = [r for r in apply_manual(ranges, meta, clip.get("title", cid)) if r["end"] > s and r["start"] < e]
    return save_clip(job, cid, ranges=ranges, meta_update={"outer": [s, e], "silence_stats": stats})


def set_silences(job: Path, cid: str, enabled: bool, min_pause_ms: float, min_keep_ms: float | None = None) -> dict[str, Any]:
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    edl = load_edl(job, clip)
    min_pause = max(0.15, float(min_pause_ms) / 1000.0)
    meta0 = load_meta(job, cid)
    min_keep = max(0.0, float(min_keep_ms) / 1000.0) if min_keep_ms is not None else min_keep_setting(meta0, load_preset(job))
    outer = meta0.get("outer")
    s, e = (float(outer[0]), float(outer[1])) if outer else (float(edl["ranges"][0]["start"]), float(edl["ranges"][-1]["end"]))
    stats: dict[str, Any] = {}
    ranges = compute_ranges(source_path(job, plan), s, e, silences=enabled, min_pause=min_pause, beat=clip.get("title", cid),
                            words=word_spans(job, s, e), params=pauses.pause_params(load_preset(job)),
                            min_keep=min_keep, stats=stats)
    ranges = apply_manual(ranges, load_meta(job, cid), clip.get("title", cid))
    return save_clip(job, cid, ranges=ranges,
                     meta_update={"silences": {"enabled": bool(enabled), "min_pause_ms": round(min_pause * 1000),
                                               "min_keep_ms": round(min_keep * 1000)},
                                  "silence_stats": stats})


def _spans_add(spans: list[list[float]], a: float, b: float) -> list[list[float]]:
    items = sorted([list(x) for x in spans] + [[a, b]])
    out: list[list[float]] = []
    for s0, e0 in items:
        if out and s0 <= out[-1][1] + 0.01:
            out[-1][1] = max(out[-1][1], e0)
        else:
            out.append([s0, e0])
    return [[round(x, 3), round(y, 3)] for x, y in out]


def _spans_sub(spans: list[list[float]], a: float, b: float) -> list[list[float]]:
    out = []
    for s0, e0 in spans:
        if e0 <= a or s0 >= b:
            out.append([s0, e0])
            continue
        if s0 < a:
            out.append([s0, a])
        if e0 > b:
            out.append([b, e0])
    return [[round(x, 3), round(y, 3)] for x, y in out if y - x > 0.02]


def apply_manual(ranges: list[dict[str, Any]], meta: dict[str, Any], beat: str) -> list[dict[str, Any]]:
    """Reaplica as decisões à mão (trechos restaurados e removidos) sobre intervalos recalculados."""
    for a, b in meta.get("restored") or []:
        ranges = add_span(ranges, a, b, beat)
    for a, b in meta.get("manual_cuts") or []:
        ranges = subtract_span(ranges, a, b)
    return ranges


def toggle_span(job: Path, cid: str, start: float, end: float, remove: bool) -> dict[str, Any]:
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    ranges = load_edl(job, clip)["ranges"]
    meta = load_meta(job, cid)
    a, b = sorted((float(start), float(end)))
    cuts, restored = meta.get("manual_cuts") or [], meta.get("restored") or []
    if remove:
        ranges = subtract_span(ranges, a, b)
        cuts, restored = _spans_add(cuts, a, b), _spans_sub(restored, a, b)
    else:
        ranges = add_span(ranges, a, b, clip.get("title", cid))
        cuts, restored = _spans_sub(cuts, a, b), _spans_add(restored, a, b)
    return save_clip(job, cid, ranges=ranges, meta_update={"manual_cuts": cuts, "restored": restored})


def toggle_emphasis(job: Path, cid: str, segment_id: int, word_index: int) -> dict[str, Any]:
    return set_emphasis(job, cid, [(segment_id, word_index)])


def set_emphasis(job: Path, cid: str, words: list[tuple[int, int]], on: bool | None = None) -> dict[str, Any]:
    """Ênfase de legenda em várias palavras de uma vez (seleção com Shift/Ctrl no painel).

    on=None alterna: se todas já têm ênfase, tira de todas; senão, põe em todas.
    """
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    pres = clip.get("presentation") or {}
    current = list(pres.get("emphasisWords") or [])
    keys = list(dict.fromkeys((int(s), int(w)) for s, w in words))
    if not keys:
        raise ValueError("Selecione ao menos uma palavra.")
    have = {(int(e.get("segmentId", -1)), int(e.get("wordIndex", -1))) for e in current}
    if on is None:
        on = not all(k in have for k in keys)
    if not on:
        current = [e for e in current if (int(e.get("segmentId", -1)), int(e.get("wordIndex", -1))) not in set(keys)]
    else:
        segs = {int(s.get("id", -1)): s for s in _transcript(job).get("segments", [])}
        for sid, wi in keys:
            if (sid, wi) in have:
                continue
            seg = segs.get(sid)
            if seg is None or wi >= len(seg.get("words") or []):
                raise ValueError("Palavra fora da transcrição.")
            w = seg["words"][wi]
            current.append({"segmentId": sid, "wordIndex": wi, "word": w["word"].strip(),
                            "sourceStart": float(w.get("source_start", w["start"])), "role": "core"})
    current.sort(key=lambda e: float(e.get("sourceStart", 0)))
    return save_clip(job, cid, presentation={"emphasisWords": current})


def set_hook(job: Path, cid: str, lines: list[str], accent_line: int | None, label: str | None = None) -> dict[str, Any]:
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    hook = dict((clip.get("presentation") or {}).get("openingHook") or {"model": "editorial"})
    if label is not None:
        if label.strip():
            hook["label"] = label.strip()[:48]
        else:
            hook.pop("label", None)
    if lines is None:
        lines = hook.get("lines") or []
    hook["lines"] = [str(x).strip() for x in lines if str(x).strip()][:3]
    if not hook["lines"]:
        raise ValueError("O hook precisa de ao menos uma linha.")
    if accent_line is not None:
        hook["accentLine"] = max(0, min(int(accent_line), len(hook["lines"]) - 1))
    # Hook editado no painel: as linhas e a linha de destaque passam a valer como escritas
    # (textStyle.hook presente; sem ele a composição mantém o balanceamento antigo).
    ts = dict((clip.get("presentation") or {}).get("textStyle") or {})
    ts.setdefault("hook", {})
    return save_clip(job, cid, presentation={"openingHook": hook, "textStyle": ts})


TEXT_KEYS = {"font", "emphFont", "uppercase", "shadow", "stroke", "glow", "box", "boxOpacity", "emphColor", "blend", "emphBlend"}
POS_KEYS = {"align", "y", "maxWidth", "scale"}
LABEL_KEYS = {"labelShow", "labelPos", "labelBg", "labelColor", "labelFont", "labelUppercase"}
HOOK_KEYS = TEXT_KEYS | POS_KEYS | LABEL_KEYS | {"startSec", "endSec", "anim", "motion", "hideCaptions"}
CAPTION_KEYS = TEXT_KEYS | POS_KEYS | {"wordsPerLine"}
# Frase em destaque: estilo próprio (cor, tamanho relativo à legenda, base e animação).
PHRASE_KEYS = TEXT_KEYS | {"color", "scale", "y", "anim", "motion", "align", "perLine"}
# Capa (thumbnail): o mesmo visual do hook, mais o enquadramento da imagem (zoom, posição) e o degradê de leitura.
# Campo ausente = herda do hook. imgScale/imgX/imgY são do corte (o frame é dele) e não vão para os outros cortes.
COVER_IMG_KEYS = {"imgScale", "imgX", "imgY"}
COVER_KEYS = TEXT_KEYS | POS_KEYS | LABEL_KEYS | COVER_IMG_KEYS | {"shade"}
BLEND_MODES = {"normal", "multiply", "screen", "overlay", "darken", "lighten", "color-dodge", "color-burn", "hard-light",
               "soft-light", "difference", "exclusion", "hue", "saturation", "color", "luminosity"}
PHRASE_ANIMS = {"palavra", "subir", "pop", "fade", "impacto"}
# Motor de animação (remotion/shortform/motion.ts): unidade, ritmo e as fases de entrada/saída.
MOTION_UNITS = {"letra", "palavra", "linha", "bloco"}
MOTION_CURVES = {"suave", "expo", "preciso", "ressalto", "inout", "linear"}
MOTION_STATE = {"x": (-600, 600), "y": (-600, 600), "scale": (0, 4), "rot": (-180, 180), "opacity": (0, 1),
                "blur": (0, 60), "track": (-0.2, 2)}
ALIGNS = {"left", "center", "right", "justify"}


def _clean_motion(m: Any) -> dict[str, Any]:
    """Valida e limita a especificação de animação vinda do painel."""
    if not isinstance(m, dict):
        raise ValueError("Animação inválida")
    out: dict[str, Any] = {}
    if m.get("preset") is not None:
        out["preset"] = str(m["preset"])[:24]
    if m.get("unit") is not None:
        if m["unit"] not in MOTION_UNITS:
            raise ValueError(f"Unidade de animação desconhecida: {m['unit']}")
        out["unit"] = m["unit"]
    if m.get("sync") is not None:
        if m["sync"] not in {"fala", "ritmo"}:
            raise ValueError(f"Ritmo desconhecido: {m['sync']}")
        out["sync"] = m["sync"]
    for ph in ("in", "out"):
        p = m.get(ph)
        if p is None:
            continue
        if not isinstance(p, dict):
            raise ValueError("Fase de animação inválida")
        q: dict[str, Any] = {}
        if p.get("dur") is not None:
            q["dur"] = max(0, min(3000, round(float(p["dur"]))))
        if p.get("stagger") is not None:
            q["stagger"] = max(0, min(1000, round(float(p["stagger"]))))
        if p.get("curve") is not None:
            if p["curve"] not in MOTION_CURVES:
                raise ValueError(f"Curva desconhecida: {p['curve']}")
            q["curve"] = p["curve"]
        if p.get("mask") is not None:
            q["mask"] = bool(p["mask"])
        st = {}
        for k, v in (p.get("state") or {}).items():
            if k in MOTION_STATE and v is not None:
                lo, hi = MOTION_STATE[k]
                st[k] = max(lo, min(hi, round(float(v), 4)))
        q["state"] = st
        out[ph] = q
    return out
FONT_EXTS = {".ttf", ".otf", ".woff", ".woff2"}
TEXT_MARKER = "# Visual salvo pelo painel (\"Salvar como padrão do projeto\"); o painel reescreve daqui para baixo."


def list_fonts() -> list[dict[str, str]]:
    """Fontes de public/fonts (soltar um .ttf lá basta para aparecer no painel e no render)."""
    root = REPO / "public" / "fonts"
    out = []
    for f in sorted(root.rglob("*")):
        if f.suffix.lower() in FONT_EXTS and f.is_file():
            rel = f.relative_to(root).as_posix()
            if rel.startswith("substituta/"):
                continue  # substituta de fonte local ausente: aparece pelo nome da original
            label = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", f.stem).replace("-", " ").replace("_", " ")
            item = {"path": rel, "label": re.sub(r"\s+", " ", label).strip()}
            if rel.startswith("google/"):
                item["source"] = "google"
            out.append(item)
    from . import fonts as fontlib

    for rel in fontlib.local_missing(root):
        if (root / fontlib.SUBST / rel).is_file():
            label = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", Path(rel).stem).replace("-", " ")
            out.append({"path": rel, "label": f"{label} (substituta)", "source": "substituta"})
    return out


def _clean_look(look: dict[str, Any] | None, keys: set[str]) -> dict[str, Any]:
    """Só campos conhecidos e definidos; None remove (volta ao padrão do estilo)."""
    fonts = {f["path"] for f in list_fonts()}
    out = {}
    for k, v in (look or {}).items():
        if k not in keys or v is None or v == "":
            continue
        if k in {"font", "emphFont", "labelFont"} and v not in fonts:
            from . import fonts as fontlib

            if not fontlib.ensure(v) and not fontlib.ensure_substitute(v):  # Google: baixa agora
                raise ValueError(f"Fonte ausente em public/fonts: {v}")
        if k in {"blend", "emphBlend"} and v not in BLEND_MODES:
            raise ValueError(f"Mesclagem desconhecida: {v}")
        if k == "anim" and "color" in keys and v not in PHRASE_ANIMS:
            raise ValueError(f"Animação de frase desconhecida: {v}")
        if k == "motion":
            v = _clean_motion(v)
        if k == "align" and v not in ALIGNS:
            raise ValueError(f"Alinhamento desconhecido: {v}")
        if k == "perLine":
            v = max(1, min(8, int(v)))
        if k == "imgScale":
            v = max(1.0, min(4.0, round(float(v), 3)))
        if k in {"imgX", "imgY"}:
            v = max(-100.0, min(100.0, round(float(v), 2)))
        if k == "shade":
            v = max(0.0, min(1.0, round(float(v), 3)))
        if k == "hideCaptions":
            if not v:
                continue  # desligado = padrão (a legenda aparece junto do hook)
            v = True
        out[k] = v
    return out


def _merge_text_style(cur: dict[str, Any] | None, patch: dict[str, Any]) -> dict[str, Any]:
    ts = {k: dict(v) for k, v in (cur or {}).items() if isinstance(v, dict)}
    for part, keys in (("hook", HOOK_KEYS), ("captions", CAPTION_KEYS), ("phrase", PHRASE_KEYS), ("cover", COVER_KEYS)):
        if part not in patch:
            continue
        merged = {**ts.get(part, {}), **(patch[part] or {})}
        ts[part] = _clean_look(merged, keys)
    return ts


def set_text_style(job: Path, cid: str, patch: dict[str, Any]) -> dict[str, Any]:
    """Tipografia/posição do hook, do pill e da legenda (presentation.textStyle) de um corte."""
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    cur_ts = (clip.get("presentation") or {}).get("textStyle") or {}
    ts = _merge_text_style(cur_ts, patch)
    # Sem mudança real: não toca no corte nem na aprovação.
    return save_clip(job, cid, presentation={"textStyle": ts}) if ts != cur_ts else {"ok": True, "clip_id": cid}


def _visual_of(clip: dict[str, Any]) -> dict[str, Any]:
    """Todo o visual de um corte: estilo, tipografia/posições (hook, pill, legenda) e o texto do pill.
    Não inclui o texto do hook, as ênfases nem as bordas."""
    pres = clip.get("presentation") or {}
    ts = json.loads(json.dumps(pres.get("textStyle") or {}))
    if isinstance(ts.get("cover"), dict):
        ts["cover"] = {k: v for k, v in ts["cover"].items() if k not in COVER_IMG_KEYS}
        if not ts["cover"]:
            ts.pop("cover")
    return {"style": style_from_presentation(clip), "textStyle": ts,
            "label": (pres.get("openingHook") or {}).get("label"),
            "joins": joins_mod.setting(pres.get("joins")), "zoom": zoom_of(clip),
            "transitions": transition_rule(pres.get("transitions"))}


TRANSITION_RULE_KEYS = ("effect", "sound", "volume", "at")


def transition_rule(cfg: Any) -> dict[str, Any]:
    """A regra geral das transições (efeito, som, volume, onde entram), sem as escolhidas por emenda: é o que vai para
    o padrão do projeto e para "Usar em todos os cortes". Sem nada definido = {} (corte seco, o padrão)."""
    if not isinstance(cfg, dict):
        return {}
    return {k: json.loads(json.dumps(cfg[k])) for k in TRANSITION_RULE_KEYS if k in cfg}


def visual_scope(job: Path, cid: str) -> dict[str, Any]:
    """Quais cortes mudariam com "Usar este visual em todos os cortes" e quais estão aprovados."""
    plan = read_json(_plan_path(job))
    src = _visual_of(_clip(plan, cid))
    change, approved = [], []
    for c in plan.get("clips", []):
        if c["id"] == cid or c.get("status") == "withdrawn" or c.get("render_status") == "passed":
            continue
        if _visual_of(c) != src:
            change.append({"id": c["id"], "title": c.get("title", c["id"])})
            if c.get("human_decision") == "approved":
                approved.append(c["id"])
    return {"change": change, "approved": approved}


def apply_visual_all(job: Path, cid: str) -> dict[str, Any]:
    plan = read_json(_plan_path(job))
    src = _visual_of(_clip(plan, cid))
    return {"ok": True, "applied": apply_visual(job, src, [item["id"] for item in visual_scope(job, cid)["change"]])}


def apply_visual(job: Path, src: dict[str, Any], targets: list[str]) -> list[str]:
    """Aplica um visual (formato de _visual_of) aos cortes indicados; a imagem da capa de cada um fica como está."""
    sf = src["style"]
    done = []
    for target in targets:
        c = _clip(read_json(_plan_path(job)), target)
        if _visual_of(c) == src:
            continue
        pres_c = c.get("presentation") or {}
        ts_c = json.loads(json.dumps(src["textStyle"]))
        own_img = {k: v for k, v in ((pres_c.get("textStyle") or {}).get("cover") or {}).items() if k in COVER_IMG_KEYS}
        if own_img:
            ts_c["cover"] = {**(ts_c.get("cover") or {}), **own_img}
        pres: dict[str, Any] = {"shortformStyle": dict(sf),
                                "captionPreset": SHORTFORM_TO_CLIPFORGE_CAP.get(sf["captions"], "widescreen-clean"),
                                "textStyle": ts_c,
                                "zoom": dict(src["zoom"])}
        if src["joins"]:
            pres["joins"] = dict(src["joins"])
        if src.get("transitions"):
            # A regra vem do visual; as transições escolhidas por emenda neste corte ficam.
            cur_t = dict(pres_c.get("transitions") or {})
            pres["transitions"] = {**{k: v for k, v in cur_t.items() if k not in TRANSITION_RULE_KEYS},
                                   **json.loads(json.dumps(src["transitions"]))}
        hook = dict(pres_c.get("openingHook") or {})
        if hook:
            if src["label"]:
                hook["label"] = src["label"]
            else:
                hook.pop("label", None)
            if sf.get("headline") != "none":
                hook["model"] = SHORTFORM_TO_HOOK_MODEL.get(sf["headline"], hook.get("model", "editorial"))
            pres["openingHook"] = hook
        save_clip(job, target, presentation=pres)
        done.append(target)
    return done


def save_project_default(job: Path, cid: str) -> Path:
    """Grava todo o visual do corte como padrão do preset (bloco panel:), preservando o resto do YAML."""
    v = _visual_of(_clip(read_json(_plan_path(job)), cid))
    name = load_preset(job).get("name", DEFAULT_PRESET)
    path = PRESETS_DIR / f"{name}.yaml"
    raw = path.read_text(encoding="utf-8").split(TEXT_MARKER)[0].rstrip() + "\n\n"
    style = {k: v["style"][k] for k in ("edit", "headline", "captions", "accent", "elements") if k in v["style"]}
    panel = {"style": style, "text": v["textStyle"], "label": v["label"] or "", "zoom": v["zoom"]}
    if v["joins"]:
        panel["joins"] = v["joins"]
    if v.get("transitions"):
        panel["transitions"] = v["transitions"]
    block = yaml.safe_dump({"panel": panel},
                           allow_unicode=True, sort_keys=False, default_flow_style=False)
    path.write_text(raw + TEXT_MARKER + "\n" + block, encoding="utf-8")
    return path


def source_to_output(ranges: list[dict[str, Any]], t: float, *, prefer: str = "next") -> float | None:
    """Segundo da fonte → segundo no corte (timeline sem silêncios). Fora dos trechos: encosta no vizinho."""
    cursor = 0.0
    prev_end = None
    for r in ranges:
        a, b = float(r["start"]), float(r["end"])
        if a <= t <= b:
            return cursor + t - a
        if t < a:
            return cursor if prefer == "next" or prev_end is None else prev_end
        cursor += b - a
        prev_end = cursor
    return prev_end


def repair_eaten_words(job: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Devolve palavras comidas pela remoção de silêncio nos cortes já vestidos, sem mexer em bordas nem em cortes à mão."""
    plan = read_json(_plan_path(job))
    report: dict[str, Any] = {}
    for clip in plan.get("clips", []):
        cid = clip["id"]
        if clip.get("status") == "withdrawn" or not is_dressed(job, clip):
            continue
        ranges = load_edl(job, clip)["ranges"]
        s, e = float(ranges[0]["start"]), float(ranges[-1]["end"])
        meta = load_meta(job, cid)
        words = word_spans(job, s, e)
        bad = eaten_words(ranges, words, s, e, meta.get("manual_cuts"))
        if not bad:
            continue
        text = []
        for seg in _transcript(job, cid).get("segments", []):
            for w in seg.get("words") or []:
                ws = float(w.get("source_start", w["start"]))
                if any(abs(ws - b[0]) < 1e-6 for b in bad):
                    text.append({"word": w["word"].strip(), "at": round(ws, 2), "t_clip": round(ws - s, 2)})
        report[cid] = text
        if not dry_run:
            fixed = protect_words(ranges, words, s, e, clip.get("title", cid), meta.get("manual_cuts"))
            save_clip(job, cid, ranges=fixed, user_edit=False, meta_update={"words_protected_at": _now()})
    return {"clips": report, "words": sum(len(v) for v in report.values()), "dry_run": dry_run}


def apply_curation(job: Path, data: dict[str, Any]) -> list[str]:
    """Grava a curadoria complementar (social_copy, emphasisWords, editStyle com cues em segundos da fonte)."""
    changed = []
    for cid, item in (data.get("clips") or {}).items():
        plan = read_json(_plan_path(job))
        clip = _clip(plan, cid)
        pres: dict[str, Any] = {}
        if item.get("emphasisWords"):
            pres["emphasisWords"] = item["emphasisWords"]
        if item.get("openingHook"):
            pres["openingHook"] = {**((clip.get("presentation") or {}).get("openingHook") or {}), **item["openingHook"]}
        if item.get("editStyle"):
            ranges = load_edl(job, clip).get("ranges") or _resolve_clip_ranges(clip)
            cues = []
            for cue in item["editStyle"].get("cues", []):
                s0 = source_to_output(ranges, float(cue["startSec"]), prefer="next")
                s1 = source_to_output(ranges, float(cue["endSec"]), prefer="prev")
                if s0 is None or s1 is None:
                    continue
                f0, f1 = round(s0 * FPS), round(s1 * FPS)
                if f1 - f0 < 15:
                    f1 = f0 + 45
                cues.append({"startFrame": f0, "endFrame": f1, "text": str(cue["text"])[:40]})
            if cues:
                pres["editStyle"] = {"style": item["editStyle"]["style"], "cues": cues[:12]}
        fields = {"social_copy": item["social_copy"]} if item.get("social_copy") else None
        save_clip(job, cid, presentation=pres or None, fields=fields)
        changed.append(cid)
    return changed


def set_cover(job: Path, cid: str, frame: int) -> dict[str, Any]:
    return save_clip(job, cid, presentation={"coverFrame": max(0, int(frame))})


def set_style(job: Path, cid: str, style: dict[str, Any]) -> dict[str, Any]:
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    cur = style_from_presentation(clip)
    sf = {
        **cur,
        **{k: style[k] for k in ("edit", "headline", "captions", "accent") if style.get(k)},
        "elements": {**cur.get("elements", {}), **{k: bool(v) for k, v in (style.get("elements") or {}).items()}},
    }
    pres: dict[str, Any] = {"shortformStyle": sf,
                            "captionPreset": SHORTFORM_TO_CLIPFORGE_CAP.get(sf["captions"], "widescreen-clean")}
    hook = dict((clip.get("presentation") or {}).get("openingHook") or {})
    if hook and sf["headline"] != "none":
        hook["model"] = SHORTFORM_TO_HOOK_MODEL.get(sf["headline"], hook.get("model", "editorial"))
        pres["openingHook"] = hook
    return save_clip(job, cid, presentation=pres)


ZOOM_DEFAULT = {"anchor": "face", "intensity": 25, "curve": "suave", "effect": "fixo", "inMs": 250, "easing": "suave",
                "alternate": True}
ZOOM_EFFECTS = ("pulso", "fixo", "entrada", "empurrao", "impacto")
ZOOM_EASINGS = ("suave", "linear", "forte", "elastico")
# Campos que um trecho marcado pode sobrescrever do zoom global.
ZOOM_SEGMENT_KEYS = ("anchor", "x", "y", "intensity", "effect", "inMs", "easing")


def zoom_of(clip: dict[str, Any]) -> dict[str, Any]:
    """Zoom do corte. Sem presentation.zoom, o modo vem do elemento antigo "zoom nos cortes"."""
    pres = clip.get("presentation") or {}
    z = dict(pres.get("zoom") or {})
    if "mode" not in z:
        z["mode"] = "cuts" if style_from_presentation(clip)["elements"].get("zoomCuts", True) else "off"
    if z["mode"] == "cuts":  # antigo "todas as emendas" = trechos marcados + intercalar nas emendas
        z["mode"], z["alternate"] = "marked", True
    if "effect" not in z and z.get("curve") == "seco":
        z["effect"] = "fixo"  # curva "seco" antiga = zoom fixo, sem animação
    return {**ZOOM_DEFAULT, **z}


def set_joins(job: Path, cid: str, mode: str, ms: float) -> dict[str, Any]:
    if mode not in ("none", "j", "l"):
        raise ValueError("Emenda: none, j ou l.")
    ms = round(max(0.0, min(joins_mod.MAX_MS, float(ms))) / 10) * 10
    return save_clip(job, cid, presentation={"joins": {"mode": mode, "ms": ms}})


def _refresh_join_room(job: Path, pres: dict[str, Any], ranges: list[dict[str, Any]]) -> None:
    """Recalcula o espaço sem fala de cada emenda (joins.room) para os trechos atuais: é o que impede o J/L de
    mostrar a boca mexendo no trecho cortado. Sem transcrição, fica a regra antiga (joins.plan)."""
    j = pres.get("joins")
    if not isinstance(j, dict):
        return
    j = dict(j)
    j.pop("room", None)
    if j.get("mode") in ("j", "l") and len(ranges) > 1:
        try:
            words = word_spans(job, float(ranges[0]["start"]), float(ranges[-1]["end"]))
            j["room"] = joins_mod.speech_room(ranges, words)
        except Exception:  # noqa: BLE001 - transcrição ilegível: plano sem room usa a regra antiga
            pass
    pres["joins"] = j


def set_zoom(job: Path, cid: str, patch: dict[str, Any]) -> dict[str, Any]:
    clip = _clip(read_json(_plan_path(job)), cid)
    z = zoom_of(clip)
    for k in ("mode", "anchor", "curve"):
        if patch.get(k):
            z[k] = str(patch[k])
    if patch.get("effect"):
        if patch["effect"] not in ZOOM_EFFECTS:
            raise ValueError(f"Efeito de ênfase desconhecido: {patch['effect']}")
        z["effect"] = patch["effect"]
    if patch.get("easing"):
        if patch["easing"] not in ZOOM_EASINGS:
            raise ValueError(f"Curva desconhecida: {patch['easing']}")
        z["easing"] = patch["easing"]
    if patch.get("inMs") is not None:
        z["inMs"] = int(max(40, min(2000, float(patch["inMs"]))))
    if patch.get("alternate") is not None:
        z["alternate"] = bool(patch["alternate"])
        if z["alternate"] and z["mode"] == "off":
            z["mode"] = "marked"  # intercalar é ênfase: liga junto com os trechos marcados
    if z["mode"] == "cuts":  # antigo "todas as emendas" = marcados + intercalar
        z["mode"], z["alternate"] = "marked", True
    for k in ("x", "y", "intensity"):
        if patch.get(k) is not None:
            z[k] = round(float(patch[k]), 1)
    sf = style_from_presentation(clip)
    sf["elements"] = {**sf.get("elements", {}), "zoomCuts": z["mode"] == "cuts"}
    return save_clip(job, cid, presentation={"zoom": z, "shortformStyle": sf})


# --- Tela dividida com imagens e transições (painel › Imagens / Transições) -----------------------------------

def _out_ranges(job: Path, clip: dict[str, Any]) -> list[dict[str, Any]]:
    return load_edl(job, clip)["ranges"]


def image_dir(job: Path, cid: str) -> Path:
    return work(job, "imagens") / cid


def search_images(job: Path, query: str, sources: list[str] | None = None, count: int = 8) -> dict[str, Any]:
    from .media_search import available_sources, search_candidates

    q = " ".join(str(query or "").split())[:120]
    if not q:
        raise ValueError("Escreva o que procurar.")
    res = search_candidates(q, sources=sources or None, count=max(1, min(int(count or 8), 20)), workspace=REPO)
    return {**res, "query": q, "sources": available_sources(REPO)}


def add_image(job: Path, cid: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Baixa a imagem escolhida (ou a enviada do computador) e abre uma janela de tela dividida no cursor.

    payload: item (resultado de search_images) ou upload {name, data(base64)}; at (s do corte), dur, layout."""
    import base64
    import hashlib

    from .media_search import _ext_from_bytes, download_image, is_image_bytes
    from .transitions import IMAGE_LAYOUTS, out_to_src

    clip = _clip(read_json(_plan_path(job)), cid)
    ranges = _out_ranges(job, clip)
    total = sum(float(r["end"]) - float(r["start"]) for r in ranges)
    at = max(0.0, min(float(payload.get("at") or 0.0), max(0.0, total - 0.5)))
    dur = max(0.6, min(float(payload.get("dur") or 3.0), 20.0))
    layout = payload.get("layout") if payload.get("layout") in IMAGE_LAYOUTS else "top"
    folder = image_dir(job, cid)
    folder.mkdir(parents=True, exist_ok=True)
    item = dict(payload.get("item") or {})
    up = payload.get("upload") or None
    if up:
        data = base64.b64decode(str(up.get("data") or "").split(",")[-1], validate=False)
        if len(data) > 15_000_000 or not is_image_bytes(data):
            raise ValueError("Envie um JPG, PNG, WebP ou GIF de até 15 MB.")
        name = f"img-{hashlib.sha1(data).hexdigest()[:10]}{_ext_from_bytes(data)}"
        (folder / name).write_bytes(data)
        path = folder / name
        item = {"source": "upload", "credit": "", "license": "própria", "page": ""}
    elif item.get("url"):
        tag = hashlib.sha1(str(item["url"]).encode()).hexdigest()[:10]
        path = download_image(item, folder / f"img-{tag}", workspace=REPO)
    else:
        raise ValueError("Escolha uma imagem da busca ou envie uma do computador.")
    a = out_to_src(ranges, at)
    b = out_to_src(ranges, min(total, at + dur))
    seg = image_segment(job, path, item, a, b, layout, payload.get("query"))
    return insert_image_segment(job, cid, seg)


def image_segment(job: Path, path: Path, item: dict[str, Any], source_start: float, source_end: float,
                  layout: str, query: str | None = None, seg_id: str | None = None) -> dict[str, Any]:
    """Janela de imagem em tempo de FONTE (presentation.imageSegments) para um arquivo já baixado no job."""
    seg = {"id": seg_id or f"img-{int(time.time() * 1000) % 10**9}", "sourceStart": round(source_start, 3),
           "sourceEnd": round(source_end, 3), "src": Path(path).relative_to(job).as_posix(), "layout": layout,
           "credit": str(item.get("credit") or "")[:60], "license": str(item.get("license") or "")[:40],
           "page": str(item.get("page") or "")[:300], "origin": str(item.get("source") or "")[:30]}
    if query:
        seg["query"] = str(query)[:120]
    return seg


def image_overlaps(clip: dict[str, Any], a: float, b: float) -> bool:
    return any(not (x["sourceEnd"] <= a + 0.05 or x["sourceStart"] >= b - 0.05)
               for x in (clip.get("presentation") or {}).get("imageSegments") or [])


def insert_image_segment(job: Path, cid: str, seg: dict[str, Any], *, replace: bool = True,
                         user_edit: bool = True) -> dict[str, Any] | None:
    """Grava a janela no corte. replace=True (painel) tira as que ela cobre; False (automático) não mexe em
    nenhuma já posta e devolve None se cruzar com uma."""
    clip = _clip(read_json(_plan_path(job)), cid)
    cur = (clip.get("presentation") or {}).get("imageSegments") or []
    if not replace and image_overlaps(clip, seg["sourceStart"], seg["sourceEnd"]):
        return None
    segs = [x for x in cur
            if x["sourceEnd"] <= seg["sourceStart"] + 0.05 or x["sourceStart"] >= seg["sourceEnd"] - 0.05]
    segs = sorted(segs + [seg], key=lambda x: x["sourceStart"])
    return {**save_clip(job, cid, presentation={"imageSegments": segs}, user_edit=user_edit), "image": seg}


def update_image(job: Path, cid: str, image_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    from .transitions import IMAGE_LAYOUTS, out_to_src, src_to_out

    clip = _clip(read_json(_plan_path(job)), cid)
    segs = [dict(x) for x in (clip.get("presentation") or {}).get("imageSegments") or []]
    seg = next((x for x in segs if x.get("id") == image_id), None)
    if seg is None:
        raise ValueError("Imagem não encontrada neste corte.")
    if patch.get("remove"):
        segs = [x for x in segs if x is not seg]
    else:
        if patch.get("layout") in IMAGE_LAYOUTS:
            seg["layout"] = patch["layout"]
        if "showCredit" in patch:
            seg["hideCredit"] = not bool(patch["showCredit"])
        if patch.get("dur") is not None or patch.get("at") is not None:
            ranges = _out_ranges(job, clip)
            total = sum(float(r["end"]) - float(r["start"]) for r in ranges)
            o0 = src_to_out(ranges, seg["sourceStart"]) or 0.0
            o1 = src_to_out(ranges, seg["sourceEnd"]) or (o0 + 3.0)
            if patch.get("at") is not None:
                o1, o0 = float(patch["at"]) + (o1 - o0), float(patch["at"])
            if patch.get("dur") is not None:
                o1 = o0 + max(0.6, min(20.0, float(patch["dur"])))
            o0, o1 = max(0.0, o0), min(total, o1)
            seg["sourceStart"], seg["sourceEnd"] = round(out_to_src(ranges, o0), 3), round(out_to_src(ranges, o1), 3)
    return save_clip(job, cid, presentation={"imageSegments": segs or None})


def set_transitions(job: Path, cid: str, patch: dict[str, Any]) -> dict[str, Any]:
    from .transitions import clean_patch, config_of

    clip = _clip(read_json(_plan_path(job)), cid)
    return save_clip(job, cid, presentation={"transitions": clean_patch(config_of(clip), patch)})


def set_soundtrack(job: Path, cid: str, patch: dict[str, Any]) -> dict[str, Any]:
    """Trilha sonora do corte (painel): track (arquivo da biblioteca), enabled, offset (s da trilha), volume 0-100."""
    from .soundtracks import config

    clip = _clip(read_json(_plan_path(job)), cid)
    cfg = config(job, (clip.get("presentation") or {}).get("soundtrack"), patch)
    return save_clip(job, cid, presentation={"soundtrack": cfg})


def mark_transition(job: Path, cid: str, at: float, effect: str | None = None, remove: bool = False) -> dict[str, Any]:
    """Transição no cursor (s do corte). Perto (< 0,4 s) de uma marcada à mão: troca o efeito ou tira. Senão, perto
    de uma automática (imagens, câmeras, emendas): tira só ela (fica em transitions.skip). Senão: marca uma nova."""
    from .transitions import EFFECTS, NEAR, config_of, out_to_src, points_for_job, src_to_out

    clip = _clip(read_json(_plan_path(job)), cid)
    cfg = config_of(clip)
    ranges = _out_ranges(job, clip)
    at = float(at)
    t = round(out_to_src(ranges, at), 3)

    def near_out(src: Any) -> bool:
        o = src_to_out(ranges, float(src if src is not None else -99))
        return o is not None and abs(o - at) < NEAR

    near = [m for m in cfg["marks"] if near_out(m.get("source"))]
    if near:
        marks = [m for m in cfg["marks"] if m not in near]
        if not remove and effect is not None:
            marks.append({"source": t, **({"effect": effect} if effect in EFFECTS else {})})
        cfg["marks"] = sorted(marks, key=lambda m: float(m["source"]))
        return {**save_clip(job, cid, presentation={"transitions": cfg}), "transition": "removed" if remove or effect is None else "changed"}
    auto = sorted((p for p in points_for_job(job, cid) if p["kind"] != "mark" and abs(p["at"] - at) < NEAR),
                  key=lambda p: abs(p["at"] - at))
    if auto:
        cfg["skip"] = sorted(cfg["skip"] + [{"source": round(out_to_src(ranges, auto[0]["at"]), 3)}],
                             key=lambda s: float(s["source"]))[-64:]
        return {**save_clip(job, cid, presentation={"transitions": cfg}), "transition": "skipped"}
    if remove:
        raise ValueError("Nenhuma transição perto do cursor (até 0,4 s). Vá até ela na prévia e tente de novo.")
    m = {"source": t}
    if effect in EFFECTS:
        m["effect"] = effect
    cfg["marks"] = sorted(cfg["marks"] + [m], key=lambda m: float(m["source"]))
    return {**save_clip(job, cid, presentation={"transitions": cfg}), "transition": "added"}


def set_boundary_transition(job: Path, cid: str, at: float, choice: dict[str, Any]) -> dict[str, Any]:
    """Transição escolhida numa emenda clicada na timeline (s do corte); só aquele ponto muda. Ver transitions.set_boundary."""
    from .transitions import config_of, set_boundary

    clip = _clip(read_json(_plan_path(job)), cid)
    cfg = set_boundary(config_of(clip), _out_ranges(job, clip), float(at), dict(choice or {}))
    return save_clip(job, cid, presentation={"transitions": cfg})


def toggle_zoom_segment(job: Path, cid: str, start: float, end: float, on: bool | None = None,
                        override: dict[str, Any] | None = None) -> dict[str, Any]:
    """Liga/desliga a ênfase (punch-in) num trecho entre cortes; override opcional de âncora/intensidade."""
    clip = _clip(read_json(_plan_path(job)), cid)
    segs = list((clip.get("presentation") or {}).get("zoomSegments") or [])
    a, b = sorted((float(start), float(end)))
    mid = (a + b) / 2
    hit = [z for z in segs if z["sourceStart"] - 0.05 <= mid <= z["sourceEnd"] + 0.05]
    if hit and (on is None or on is False or override):
        segs = [z for z in segs if z not in hit]
    if (not hit and on is not False) or (hit and override):
        item = {"sourceStart": round(a, 3), "sourceEnd": round(b, 3)}
        base = hit[0] if hit else {}
        for k in ZOOM_SEGMENT_KEYS:
            v = (override or {}).get(k, base.get(k))
            if v is not None:
                item[k] = v
        segs.append(item)
    segs.sort(key=lambda z: z["sourceStart"])
    pres: dict[str, Any] = {"zoomSegments": segs}
    z = zoom_of(clip)
    if segs and z["mode"] != "marked":
        # Marcar um trecho é pedir o modo "só nos trechos marcados".
        sf = style_from_presentation(clip)
        sf["elements"] = {**sf.get("elements", {}), "zoomCuts": False}
        pres.update(zoom={**z, "mode": "marked"}, shortformStyle=sf)
    return save_clip(job, cid, presentation=pres)


def mark_zoom_segments(job: Path, cid: str, spans: list[tuple[float, float]], on: bool | None = None) -> dict[str, Any]:
    """Ênfase no vídeo em vários trechos de uma vez (cada bloco contínuo de palavras selecionadas).

    on=None: se todos já têm ênfase, tira de todos; senão, marca os que faltam.
    """
    clip = _clip(read_json(_plan_path(job)), cid)
    segs = list((clip.get("presentation") or {}).get("zoomSegments") or [])
    spans = [tuple(sorted((float(a), float(b)))) for a, b in spans]
    if not spans:
        raise ValueError("Selecione ao menos uma palavra.")

    def covered(a: float, b: float) -> bool:
        mid = (a + b) / 2
        return any(z["sourceStart"] - 0.05 <= mid <= z["sourceEnd"] + 0.05 for z in segs)

    if on is None:
        on = not all(covered(a, b) for a, b in spans)
    res: dict[str, Any] = {}
    for a, b in spans:
        if covered(a, b) != on:
            res = toggle_zoom_segment(job, cid, a, b, on=on)
            clip = _clip(read_json(_plan_path(job)), cid)
            segs = list((clip.get("presentation") or {}).get("zoomSegments") or [])
    return res or {"ok": True}


def mark_phrases(job: Path, cid: str, spans: list[tuple[float, float]], on: bool | None = None) -> dict[str, Any]:
    """Frase em destaque (presentation.phraseSegments): cada bloco contínuo de palavras selecionadas vira uma frase
    com o estilo de textStyle.phrase. on=None: se todos já são frase, tira; senão, marca os que faltam."""
    clip = _clip(read_json(_plan_path(job)), cid)
    segs = list((clip.get("presentation") or {}).get("phraseSegments") or [])
    spans = [tuple(sorted((float(a), float(b)))) for a, b in spans]
    if not spans:
        raise ValueError("Selecione ao menos uma palavra.")

    def hits(a: float, b: float) -> list[dict[str, Any]]:
        return [p for p in segs if p["sourceStart"] < b - 0.02 and p["sourceEnd"] > a + 0.02]

    def covered(a: float, b: float) -> bool:
        mid = (a + b) / 2
        return any(p["sourceStart"] - 0.05 <= mid <= p["sourceEnd"] + 0.05 for p in segs)

    if on is None:
        on = not all(covered(a, b) for a, b in spans)
    for a, b in spans:
        old = hits(a, b)
        segs = [p for p in segs if p not in old]
        if on:
            # Sobreposição com frase existente: junta numa só.
            lo = min([a] + [p["sourceStart"] for p in old])
            hi = max([b] + [p["sourceEnd"] for p in old])
            segs.append({"sourceStart": round(lo, 3), "sourceEnd": round(hi, 3)})
    segs.sort(key=lambda p: p["sourceStart"])
    return save_clip(job, cid, presentation={"phraseSegments": segs})


def trim_gap(job: Path, cid: str, start: float, end: float, new_start: float, new_end: float) -> dict[str, Any]:
    """Ajuste à mão das bordas de uma lacuna (silêncio ou corte): vira corte/restauração manual,
    que o recálculo do slider de pausas não sobrescreve."""
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    ranges = load_edl(job, clip)["ranges"]
    meta = load_meta(job, cid)
    beat = clip.get("title", cid)
    a, b, na, nb = float(start), float(end), float(new_start), float(new_end)
    if nb - na < 0.03:
        raise ValueError("A lacuna ficaria vazia: clique nela para restaurar.")
    cuts, restored = meta.get("manual_cuts") or [], meta.get("restored") or []
    ops: list[tuple[float, float, bool]] = []
    if na < a:
        ops.append((na, a, True))
    elif na > a:
        ops.append((a, na, False))
    if nb > b:
        ops.append((b, nb, True))
    elif nb < b:
        ops.append((nb, b, False))
    for x, y, remove in ops:
        if remove:
            ranges = subtract_span(ranges, x, y)
            cuts, restored = _spans_add(cuts, x, y), _spans_sub(restored, x, y)
        else:
            ranges = add_span(ranges, x, y, beat)
            cuts, restored = _spans_sub(cuts, x, y), _spans_add(restored, x, y)
    if not ranges:
        raise ValueError("O corte precisa manter ao menos um trecho.")
    return save_clip(job, cid, ranges=ranges, meta_update={"manual_cuts": cuts, "restored": restored})


# --------------------------------------------------------------------------- player props

def _pt(points: list[dict[str, Any]], ts: float) -> dict[str, Any]:
    """O enquadramento completo num instante: posições interpoladas e os degraus (plano aberto, olhar) do momento."""
    from .framing import track_at, track_hold

    return {"ts": ts, "cx": track_at(points, ts), "cy": track_at(points, ts, "cy"), "fx": track_at(points, ts, "fx"),
            "gz": int(track_hold(points, ts, "gz", 0)), "wide": int(track_hold(points, ts, "wide", 0))}


def lock_track(data: dict[str, Any], locks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aplica "quem aparece" (fixado no painel) aos planos abertos; planos de uma pessoa ficam como estão.

    locks: [{from: segundo da fonte, side: left|right|auto}] em ordem; cada um vale até o próximo."""
    from .framing import THIRD

    orig = data.get("points", [])
    pts = list(orig)
    for shot in data.get("shots", []):
        people = shot.get("people") or []
        if shot.get("kind") != "aberto" or len(people) < 2:
            continue
        s0, s1 = float(shot["start"]), float(shot["end"])
        marks = [s0, *[float(k["from"]) for k in locks if s0 < float(k["from"]) < s1], s1]
        for a, b in zip(marks, marks[1:]):
            side = next((k["side"] for k in reversed(locks) if float(k["from"]) <= a + 1e-3), "auto")
            if side == "auto":
                continue
            k = 0 if side == "left" else len(people) - 1
            fx = people[k]
            gz = (shot.get("gaze") or [0] * len(people))[k]
            cx = fx + THIRD * gz
            cy = min(orig, key=lambda p: abs(p.get("fx", p["cx"]) - fx)).get("cy", 0.4)
            end = b - 0.001
            tail = [_pt(orig, b)] if b < s1 else []
            pts = [p for p in pts if not a - 1e-4 <= float(p["ts"]) < b - 1e-4]
            if a > s0:  # troca no meio do plano: segura o enquadramento anterior até um instante antes
                pts.append(_pt(orig, a - 0.001)
                           if not any(abs(p["ts"] - (a - 0.001)) < 1e-4 for p in pts) else
                           next(p for p in pts if abs(p["ts"] - (a - 0.001)) < 1e-4))
            look = {"cx": cx, "cy": cy, "fx": fx, "gz": gz, "wide": 1}
            pts += [{"ts": a, **look}, {"ts": end, **look}, *tail]
            pts.sort(key=lambda p: float(p["ts"]))
    return pts


def set_framing(job: Path, cid: str, side: str, at: float | None = None) -> dict[str, Any]:
    """Fixa quem aparece nos planos abertos: no corte todo (at=None) ou do instante "at" (segundos do corte) em diante."""
    if side not in ("left", "right", "auto"):
        raise ValueError("Enquadramento: left, right ou auto.")
    clip = _clip(read_json(_plan_path(job)), cid)
    pres = clip.get("presentation") or {}
    if at is None:
        locks = [] if side == "auto" else [{"from": 0.0, "side": side}]
    else:
        cur, src = 0.0, 0.0
        for a, b in joins_mod.video_ranges(load_edl(job, clip)["ranges"], joins_mod.joins_of(pres)):
            src = a + min(max(0.0, float(at) - cur), b - a)
            if float(at) < cur + b - a:
                break
            cur += b - a
        src = round(src, 3)
        locks = [k for k in pres.get("framingLocks") or [] if float(k["from"]) < src] + [{"from": src, "side": side}]
    return save_clip(job, cid, presentation={"framingLocks": locks})


def _remap_track(job: Path, cid: str, ranges: list[dict[str, Any]], joins: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Enquadramento (tempo de fonte) → tempo do corte, seguindo a IMAGEM (que o J/L-cut desloca).

    Cada trecho mantido ganha pontos nas bordas: numa emenda o enquadramento salta junto com a imagem, sem
    deslizar de um trecho para o outro."""
    from .framing import track_at

    f = preview_dir(job, cid) / "track-source.json"
    if not f.is_file():
        return []
    data = read_json(f)
    if not data.get("points"):
        return []
    plan = read_json(_plan_path(job)) if _plan_path(job).is_file() else None
    pres = (_clip(plan, cid).get("presentation") or {}) if plan else {}
    pts = lock_track(data, pres.get("framingLocks") or [])
    out: list[dict[str, Any]] = []
    cur = 0.0
    for a, b in joins_mod.video_ranges(ranges, joins):
        inner = [_pt(pts, float(p["ts"])) | {k: p[k] for k in ("cx", "cy", "fx", "gz", "wide") if k in p}
                 for p in pts if a < float(p["ts"]) < b]
        for row in [_pt(pts, a), *inner, _pt(pts, b - 0.001)]:
            out.append({"t": round(cur + float(row["ts"]) - a, 3), "cx": round(float(row["cx"]), 4),
                        "cy": round(float(row["cy"]), 4), "fx": round(float(row["fx"]), 4),
                        "gz": int(row["gz"]), "wide": int(row["wide"])})
        cur += b - a
    return out


def player_props(job: Path, cid: str) -> dict[str, Any]:
    """Props da ShortformComposition para o @remotion/player: as mesmas do render, tocando o proxy por trechos."""
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    pres = clip.get("presentation") or {}
    pdir = preview_dir(job, cid)
    edl = load_edl(job, clip)
    ranges = edl["ranges"]
    entry = {m["clip_id"]: m for m in load_proxy_manifest(job)}.get(cid)
    if entry and (work(job, "proxies") / entry["proxy_filename"]).is_file():
        ensure_framing(job, cid)
    if not entry or not (work(job, "proxies") / entry["proxy_filename"]).is_file():
        # Proxy é descartável (limpeza de _trabalho/): refaz só ele, a edição fica no edl/meta.
        entry = ensure_proxy(job, plan, clip, start=min(float(r["start"]) for r in ranges),
                             end=max(float(r["end"]) for r in ranges))
    h0 = float(entry["headroom_start"])
    if not (pdir / "edit-data.json").is_file():
        rebuild_derived(job, plan, clip, edl)
    total = round(sum(float(r["end"]) - float(r["start"]) for r in ranges), 3)
    ver = (work(job, "proxies") / entry["proxy_filename"]).stat().st_size
    tl = timeline(ranges)
    sfx = work(job, "sfx") / f"{cid}.wav"
    return {
        "clipId": cid,
        "title": clip.get("title", cid),
        "videoSrc": "",
        "inPointSeconds": 0,
        "outPointSeconds": total,
        "proxyHeadroomStart": 0,
        **framing_props(clip),  # planos que não cobrem o corte editado ficam de fora (automático), como no render
        "captions": read_json(pdir / "captions.json") if (pdir / "captions.json").is_file() else [],
        "cues": read_json(pdir / "caption-cues.json") if (pdir / "caption-cues.json").is_file() else [],
        "editData": read_json(pdir / "edit-data.json"),
        "track": _remap_track(job, cid, ranges, joins_mod.joins_of(pres)),
        **({"framingWarning": w} if (w := framing_warning(job, cid)) else {}),
        "mattingOverlays": [],
        "cutFrames": [round(row["video_start_in_output"] * FPS) for row in tl[1:]],
        "transitions": _transition_points(job, cid),
        **({"sfxSrc": f"sfx/{cid}"} if sfx.is_file() and sfx.stat().st_size > 44 else {}),
        # Imagem e áudio em trilhas separadas: o J/L-cut desloca só o corte de imagem.
        "segments": [
            {"src": f"/proxy/{cid}?v={ver}", "fromSec": round(a - h0, 3), "durSec": round(b - a, 3)}
            for a, b in joins_mod.video_ranges(ranges, joins_mod.joins_of(pres))
        ],
        "audioSegments": [
            {"src": f"/proxy/{cid}?v={ver}", "fromSec": round(float(r["start"]) - h0, 3), "durSec": round(float(r["end"]) - float(r["start"]), 3)}
            for r in ranges
        ],
        "durationInFrames": max(1, round(total * FPS)),
    }


def fix_word(job: Path, cid: str, seg: int, wi: int, text: str) -> dict[str, Any]:
    """Corrige o texto de uma palavra da transcrição neste corte (legenda e painel); o tempo da palavra não muda.

    Fica em edit-meta.json ("word_fixes"), então entra no desfazer; o transcript.json do job não é tocado."""
    text = " ".join(str(text).split())
    if not text:
        raise ValueError("A palavra não pode ficar vazia (para tirar a palavra do vídeo, use Del).")
    if len(text) > 40:
        raise ValueError("Correção longa demais para uma palavra (até 40 caracteres).")
    base = _transcript(job)
    segm = next((sg for sg in base.get("segments", []) if int(sg.get("id", -1)) == int(seg)), None)
    if segm is None or not 0 <= int(wi) < len(segm.get("words") or []):
        raise ValueError("Palavra não encontrada na transcrição.")
    original = str(segm["words"][int(wi)]["word"]).strip()
    meta = load_meta(job, cid)
    fixes = dict(meta.get("word_fixes") or {})
    key = f"{int(seg)}:{int(wi)}"
    if text == original:
        fixes.pop(key, None)  # voltou ao texto original: some a correção
    else:
        fixes[key] = text
    meta["word_fixes"] = fixes
    save_meta(job, cid, meta)  # antes do save_clip: as legendas são refeitas lendo a correção
    return save_clip(job, cid)


def hide_words(job: Path, cid: str, words: list[tuple[int, int]], hidden: bool) -> dict[str, Any]:
    """Oculta palavras da legenda sem cortar o vídeo: o áudio e os tempos ficam iguais, a palavra só não aparece.

    Para palavras duplicadas ou inventadas pela transcrição. Fica em word_fixes com texto vazio (entra no desfazer);
    mostrar de novo volta ao texto original da transcrição."""
    if not words:
        raise ValueError("Nenhuma palavra selecionada.")
    meta = load_meta(job, cid)
    fixes = dict(meta.get("word_fixes") or {})
    for seg, wi in words:
        key = f"{int(seg)}:{int(wi)}"
        if hidden:
            fixes[key] = ""
        elif fixes.get(key) == "":
            fixes.pop(key)
    meta["word_fixes"] = fixes
    save_meta(job, cid, meta)
    return save_clip(job, cid)


def clip_words(job: Path, cid: str, context: float = 8.0) -> dict[str, Any]:
    """Palavras do trecho e do entorno, marcadas como dentro, removidas (silêncio/manual) ou fora das bordas."""
    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    edl = load_edl(job, clip)
    ranges = edl["ranges"]
    tl = timeline(ranges)
    s, e = float(ranges[0]["start"]), float(ranges[-1]["end"])
    emph = {(int(x.get("segmentId", -1)), int(x.get("wordIndex", -1))) for x in (clip.get("presentation") or {}).get("emphasisWords") or []}
    phrases = [(float(p["sourceStart"]), float(p["sourceEnd"])) for p in (clip.get("presentation") or {}).get("phraseSegments") or []]
    fixes = load_meta(job, cid).get("word_fixes") or {}
    base_text = {(int(sg.get("id", -1)), i): str(w.get("word", "")).strip()
                 for sg in _transcript(job).get("segments", []) for i, w in enumerate(sg.get("words") or [])}
    words = []
    for seg in _transcript(job, cid).get("segments", []):
        for wi, w in enumerate(seg.get("words") or []):
            ws = float(w.get("source_start", w["start"]))
            we = float(w.get("source_end", w["end"]))
            if we < s - context or ws > e + context:
                continue
            mid = (ws + we) / 2
            out_t = None
            kept = 0.0
            for r, row in zip(ranges, tl):
                ov = min(we, float(r["end"])) - max(ws, float(r["start"]))
                if ov > 0:
                    if out_t is None:
                        out_t = round(row["video_start_in_output"] + max(0.0, ws - float(r["start"])), 3)
                    kept += ov
            # Timestamps de palavra costumam invadir a pausa: só conta como removida se quase nada ficou.
            if out_t is not None and kept < min(0.18, 0.5 * max(0.01, we - ws)):
                out_t = None
            state = "in" if out_t is not None else ("cut" if s <= mid <= e else "out")
            hidden = fixes.get(f"{int(seg.get('id', -1))}:{wi}") == ""
            words.append({"seg": int(seg.get("id", -1)), "wi": wi,
                          "text": base_text.get((int(seg.get("id", -1)), wi), "") if hidden else w["word"].strip(),
                          "hidden": hidden, "start": round(ws, 3),
                          "end": round(we, 3), "state": state, "t": out_t, "emph": (int(seg.get("id", -1)), wi) in emph,
                          "fixed": f"{int(seg.get('id', -1))}:{wi}" in fixes and not hidden,
                          "phrase": any(a - 0.02 <= mid <= b + 0.02 for a, b in phrases)})
    meta = load_meta(job, cid)
    silences, min_pause = silence_settings(meta, load_preset(job))
    manual = meta.get("manual_cuts") or []
    touched = manual + (meta.get("restored") or [])
    gaps = []
    for r0, r1 in zip(ranges, ranges[1:]):
        a, b = float(r0["end"]), float(r1["start"])
        if b - a < 0.02:
            continue
        ov = sum(max(0.0, min(b, y) - max(a, x)) for x, y in manual)
        gaps.append({"start": round(a, 3), "end": round(b, 3), "dur": round(b - a, 3),
                     "kind": "manual" if ov >= 0.5 * (b - a) else "silence",
                     "adjusted": any(x <= b + 0.02 and y >= a - 0.02 for x, y in touched),
                     "t": round(sum(float(r["end"]) - float(r["start"]) for r in ranges if float(r["end"]) <= a + 1e-6), 3)})
    for w in words:
        if w["state"] == "cut":
            g = next((g for g in gaps if g["start"] - 0.05 <= (w["start"] + w["end"]) / 2 <= g["end"] + 0.05), None)
            w["cut"] = g["kind"] if g else "silence"
    return {
        "clip_id": cid,
        "gaps": gaps,
        "total": round(sum(float(r["end"]) - float(r["start"]) for r in ranges), 3),
        "ranges": [{"start": r["start"], "end": r["end"]} for r in ranges],
        "window": [round(s - context, 3), round(e + context, 3)],
        "words": words,
        "silences": {"enabled": silences, "min_pause_ms": round(min_pause * 1000),
                     "min_keep_ms": round(min_keep_setting(meta, load_preset(job)) * 1000),
                     "ignored": int((meta.get("silence_stats") or {}).get("ignored", 0))},
        "edited_at": meta.get("edited_at"),
        "boundaries": _boundaries(job, cid, clip, ranges),
        "joins": joins_mod.summary(ranges, joins_mod.joins_of(clip.get("presentation") or {})),
    }


def _boundaries(job: Path, cid: str, clip: dict[str, Any], ranges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from .transitions import boundaries_for_job

    try:
        return boundaries_for_job(job, cid, clip, ranges)
    except Exception:  # noqa: BLE001 - a timeline abre mesmo se o cálculo das emendas falhar
        return []


def waveform(job: Path, cid: str) -> dict[str, Any]:
    """Picos de áudio do proxy (cache em preview/<id>/proxy-waveform.json), com o início do proxy em tempo de fonte."""
    entry = {m["clip_id"]: m for m in load_proxy_manifest(job)}.get(cid)
    if not entry:
        return {"peaksPerSec": 0, "max": [], "start": 0}
    proxy = work(job, "proxies") / entry["proxy_filename"]
    out = preview_dir(job, cid) / "proxy-waveform.json"
    if not out.is_file() or out.stat().st_mtime < proxy.stat().st_mtime:
        out.parent.mkdir(parents=True, exist_ok=True)
        gen_waveform(proxy, out, bins_per_sec=50)
    data = read_json(out)
    return {"peaksPerSec": data.get("peaksPerSec", 50), "max": data.get("max") or data.get("peaks") or [],
            "start": float(entry["headroom_start"])}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Veste os cortes aprovados na curadoria com o preset do canal (sem LLM).")
    p.add_argument("--job-dir", required=True, type=Path)
    p.add_argument("--preset")
    p.add_argument("--workspace", type=Path, default=REPO)
    p.add_argument("--force", action="store_true", help="Refaz cortes já vestidos (descarta ajustes de borda).")
    p.add_argument("--apply-curation", type=Path, help="Grava a curadoria complementar (JSON) no plano, sem vestir.")
    p.add_argument("--repair-words", choices=["check", "apply"], help="Palavras comidas pelo corte de silêncio: listar ou devolver.")
    p.add_argument("--refazer-enquadramento", nargs="+", metavar="CORTE",
                   help="Refaz o enquadramento automático destes cortes (id ou número), sem aprovar nem renderizar.")
    p.add_argument("--imagem", metavar="CORTE", help="Tela dividida: busca uma imagem e coloca neste corte (só com pedido do usuário).")
    p.add_argument("--busca", help="Com --imagem: o que procurar (ex.: \"Jerusalém antiga\").")
    p.add_argument("--em", type=float, default=0.0, help="Com --imagem: segundo do corte editado onde a imagem entra.")
    p.add_argument("--dur", type=float, default=3.0, help="Com --imagem: duração em segundos (padrão 3).")
    p.add_argument("--posicao", choices=["top", "bottom", "full"], default="top", help="Com --imagem: em cima, embaixo ou tela cheia.")
    p.add_argument("--fontes", help="Com --imagem: fontes separadas por vírgula (wikimedia,openverse,archive,unsplash,pexels,google).")
    p.add_argument("--transicoes", metavar="CORTE", help="Liga transições com som neste corte (só com pedido do usuário).")
    p.add_argument("--efeito", choices=["off", "flash", "whip", "zoom", "glitch", "fade"], default="flash")
    p.add_argument("--onde", default="images", help="Com --transicoes: images,cameras,cuts (vírgulas).")
    p.add_argument("--som", default="auto", help="Com --transicoes: auto, none ou um som (whoosh, swish, impacto...).")
    args = p.parse_args(argv)

    def _cid(want: str) -> str:
        plan = read_json(_plan_path(args.job_dir))
        num = want.isdigit() and int(want)
        return next(c["id"] for c in plan["clips"] if c["id"] == want or (num and c["id"].startswith(f"clip-{num:02d}-")))

    if args.imagem:
        cid = _cid(args.imagem)
        found = search_images(args.job_dir, args.busca or "", args.fontes.split(",") if args.fontes else None, 6)
        if not found["items"]:
            print(json.dumps({"erro": "nenhuma imagem encontrada", "fontes": found["errors"]}, ensure_ascii=False))
            return 1
        res = add_image(args.job_dir, cid, {"item": found["items"][0], "at": args.em, "dur": args.dur,
                                            "layout": args.posicao, "query": found["query"]})
        print(json.dumps({"corte": cid, "imagem": res["image"], "outras_opcoes": len(found["items"]) - 1,
                          "dica": "O usuário troca a imagem, a posição ou tira na aba Imagens do painel."}, ensure_ascii=False))
        return 0
    if args.transicoes:
        cid = _cid(args.transicoes)
        onde = {k: k in args.onde.split(",") for k in ("images", "cameras", "cuts")}
        set_transitions(args.job_dir, cid, {"effect": args.efeito, "sound": args.som, "at": onde})
        print(json.dumps({"corte": cid, "transicoes": args.efeito, "onde": onde, "som": args.som}, ensure_ascii=False))
        return 0
    if args.refazer_enquadramento:
        plan = read_json(_plan_path(args.job_dir))
        done = []
        for want in args.refazer_enquadramento:
            num = want.isdigit() and int(want)
            cid = next(c["id"] for c in plan["clips"]
                       if c["id"] == want or (num and c["id"].startswith(f"clip-{num:02d}-")))
            refresh_framing(args.job_dir, cid)
            done.append(cid)
        print(json.dumps({"enquadramento_refeito": done}, ensure_ascii=False))
        return 0
    if args.repair_words:
        print(json.dumps(repair_eaten_words(args.job_dir, dry_run=args.repair_words == "check"), ensure_ascii=False, indent=1))
        return 0
    if args.apply_curation:
        done = apply_curation(args.job_dir, json.loads(args.apply_curation.read_text(encoding="utf-8-sig")))
        print(json.dumps({"applied": done}, ensure_ascii=False))
        return 0
    res = dress_job(args.job_dir, preset_name=args.preset, workspace=args.workspace.resolve(), force=args.force)
    print(json.dumps({k: v for k, v in res.items() if k != "clips"} | {"clips": len(res["clips"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
