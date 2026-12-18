"""Exportar e importar os ajustes do painel como um texto para copiar e colar (ou um .txt) em outro computador.

Tudo o que o usuário ajusta no painel está num catálogo (PARTS), em três seções:
- visual padrão do projeto (bloco panel: do preset, o "Salvar como padrão do projeto"): estilo, elementos (duas
  câmeras, enquadramento, flash), visual do hook/legenda/frase/capa, selo, zoom, emendas e a regra das transições;
- ajustes de cada corte: bordas/pausas/divisões, hook, legenda, ênfases, frases, capa, estilo, enquadramento, zoom,
  emendas, transições (inclusive as escolhidas por emenda), trilha, imagens da tela dividida (com os arquivos),
  efeitos sonoros, palavras corrigidas e ocultas, título e textos de postagem;
- fontes usadas que não vêm com o ClipForge.

O usuário marca o que vai no código (e de quais cortes) e, ao importar, o que aplicar do que veio. Cada item marcado
substitui só aquele item no destino. Os cortes só entram num lote do mesmo vídeo (mesmo sha256 da fonte), por id ou
pelo trecho; num vídeo diferente vale o visual. Códigos antigos (v1, sem catálogo) trazem tudo e continuam valendo.
"""

from __future__ import annotations

import base64
import json
import subprocess
import time
import zlib
from pathlib import Path
from typing import Any

import yaml

from . import clip_editor as ce
from .runtime import read_json, write_json

PREFIX = "CLIPFORGE1:"
CLIP_FIELDS = ("title", "source_start_seconds", "source_end_seconds", "duration_seconds", "social_copy", "presentation")
META_SKIP = {"edited_at", "edited_after_approval", "dressed_at", "dressed_version", "silence_stats", "words_protected_at"}
FONTS_DIR = ce.REPO / "public" / "fonts"
MAX_FONT_BYTES = 3 * 1024 * 1024
MAX_IMAGE_BYTES = 30 * 1024 * 1024
PRES_MACHINE = {"assets_sha256"}  # assinatura dos assets deste computador: nunca viaja

# --------------------------------------------------------------------------- catálogo

SECTIONS = [
    ("visual", "Visual padrão do projeto", "Vale para os próximos lotes, para o “Restaurar padrão” e para usar em todos os cortes."),
    ("clips", "Ajustes de cada corte", "Só entram num lote do mesmo vídeo. Ctrl+Z desfaz."),
    ("fonts", "Fontes", "Arquivos de fonte que não vêm com o ClipForge (compradas ou baixadas à mão)."),
]

PARTS: list[dict[str, str]] = [
    {"id": "v_style", "section": "visual", "label": "Estilo: edição, hook, legenda e cor de destaque"},
    {"id": "v_elements", "section": "visual", "label": "Elementos: enquadramento, duas câmeras, zoom automático, flash nos cortes"},
    {"id": "v_hook", "section": "visual", "label": "Visual do hook: fontes, posição, animação, ocultar a legenda durante o hook"},
    {"id": "v_captions", "section": "visual", "label": "Visual da legenda: fontes, cores, posição, mesclagem"},
    {"id": "v_phrase", "section": "visual", "label": "Visual da frase em destaque"},
    {"id": "v_cover", "section": "visual", "label": "Visual da capa (texto, degradê)"},
    {"id": "v_label", "section": "visual", "label": "Selo do hook (texto do pill)"},
    {"id": "v_zoom", "section": "visual", "label": "Zoom de ênfase: modo, intensidade, efeito, intercalar"},
    {"id": "v_joins", "section": "visual", "label": "Emendas J/L-cut"},
    {"id": "v_transitions", "section": "visual", "label": "Transições: efeito, som, volume e onde entram"},
    {"id": "c_edges", "section": "clips", "label": "Bordas, trechos removidos, pausas e divisões de bloco"},
    {"id": "c_hook", "section": "clips", "label": "Hook: texto e visual (inclui ocultar a legenda durante o hook)"},
    {"id": "c_captions", "section": "clips", "label": "Legenda: estilo e visual"},
    {"id": "c_emphasis", "section": "clips", "label": "Ênfases nas palavras"},
    {"id": "c_phrase", "section": "clips", "label": "Frases em destaque"},
    {"id": "c_cover", "section": "clips", "label": "Capa: frame, imagem e texto"},
    {"id": "c_style", "section": "clips", "label": "Estilo e elementos: edição, duas câmeras, flash"},
    {"id": "c_framing", "section": "clips", "label": "Enquadramento e movimento de câmera"},
    {"id": "c_zoom", "section": "clips", "label": "Zoom e trechos com ênfase (Z)"},
    {"id": "c_joins", "section": "clips", "label": "Emendas J/L-cut"},
    {"id": "c_transitions", "section": "clips", "label": "Transições: regra do corte e as escolhidas em cada emenda"},
    {"id": "c_soundtrack", "section": "clips", "label": "Trilha sonora: faixa, trecho e volume"},
    {"id": "c_images", "section": "clips", "label": "Imagens da tela dividida (posição, duração e os arquivos)"},
    {"id": "c_sfx", "section": "clips", "label": "Efeitos sonoros e ajustes de áudio"},
    {"id": "c_words", "section": "clips", "label": "Palavras corrigidas e ocultas na legenda"},
    {"id": "c_copy", "section": "clips", "label": "Título e textos de postagem"},
    {"id": "f_fonts", "section": "fonts", "label": "Fontes que não vêm com o ClipForge"},
]
PART_IDS = [p["id"] for p in PARTS]
SECTION_OF = {p["id"]: p["section"] for p in PARTS}

# Visual do projeto: onde cada item mora no bloco panel: do preset.
PANEL_TEXT = {"v_hook": "hook", "v_captions": "captions", "v_phrase": "phrase", "v_cover": "cover"}
PANEL_KEY = {"v_label": "label", "v_zoom": "zoom", "v_joins": "joins", "v_transitions": "transitions"}

# Ajustes do corte: chaves da presentation, subchaves do textStyle, campos do corte, chaves do meta e o edl.
CLIP_SPEC: dict[str, dict[str, Any]] = {
    "c_edges": {"pres": ["sourceIntervals", "splits"], "fields": ["source_start_seconds", "source_end_seconds", "duration_seconds"],
                "meta": ["manual_cuts", "restored", "silences", "outer"], "edl": True},
    "c_hook": {"pres": ["openingHook"], "text": ["hook"]},
    "c_captions": {"pres": ["captionPreset", "captionConfig", "showSubtitles", "subtitleFontSize"], "text": ["captions"]},
    "c_emphasis": {"pres": ["emphasisWords"]},
    "c_phrase": {"pres": ["phraseSegments"], "text": ["phrase"]},
    "c_cover": {"pres": ["coverFrame"], "text": ["cover"]},
    "c_style": {"pres": ["shortformStyle", "editStyle"]},
    "c_framing": {"pres": ["scenes", "framingLocks", "staticCameraX", "behindPerson"]},
    "c_zoom": {"pres": ["zoom", "zoomSegments"]},
    "c_joins": {"pres": ["joins"]},
    "c_transitions": {"pres": ["transitions"]},
    "c_soundtrack": {"pres": ["soundtrack"]},
    "c_images": {"pres": ["imageSegments"]},
    "c_sfx": {"pres": ["sfxEnabled", "sfxEvents", "sfxProfile", "audioAdjustments"]},
    "c_words": {"meta": ["word_fixes"]},
    "c_copy": {"fields": ["title", "social_copy"]},
}
_KNOWN_PRES = {k for spec in CLIP_SPEC.values() for k in spec.get("pres", [])} | {"textStyle"} | PRES_MACHINE
# Ajustes que não tiram a aprovação de um corte aprovado (como no painel).
TECHNICAL_PARTS = {"c_style", "c_framing", "c_zoom", "c_joins", "c_transitions", "c_soundtrack", "c_images", "c_cover"}


def catalog() -> dict[str, Any]:
    return {"sections": [{"id": s, "label": label, "hint": hint, "items": [p for p in PARTS if p["section"] == s]}
                         for s, label, hint in SECTIONS]}


def _clean_parts(parts: Any) -> list[str]:
    if parts is None:
        return list(PART_IDS)
    return [p for p in PART_IDS if p in set(parts)]


# --------------------------------------------------------------------------- código

def encode(data: dict[str, Any]) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return PREFIX + base64.b64encode(zlib.compress(raw, 9)).decode("ascii")


def decode(code: str) -> dict[str, Any]:
    text = "".join((code or "").split())
    if not text.startswith(PREFIX):
        raise ValueError("Isso não é um código de ajustes do ClipForge (ele começa com CLIPFORGE1:).")
    try:
        data = json.loads(zlib.decompress(base64.b64decode(text[len(PREFIX):], validate=True)).decode("utf-8"))
    except Exception:
        raise ValueError("O código está incompleto ou foi alterado. Copie de novo, do começo ao fim.") from None
    if not isinstance(data, dict) or data.get("app") != "clipforge":
        raise ValueError("Isso não é um código de ajustes do ClipForge.")
    return data


# --------------------------------------------------------------------------- recortes por item

def _copy(v: Any) -> Any:
    return json.loads(json.dumps(v))


def _panel_get(panel: dict[str, Any] | None, pid: str) -> Any:
    panel = panel or {}
    st = panel.get("style") if isinstance(panel.get("style"), dict) else None
    if pid == "v_style":
        rest = {k: v for k, v in (st or {}).items() if k != "elements"}
        return rest or None
    if pid == "v_elements":
        return (st or {}).get("elements")
    if pid in PANEL_TEXT:
        return (panel.get("text") or {}).get(PANEL_TEXT[pid])
    return panel.get(PANEL_KEY[pid]) if pid in PANEL_KEY else None


def _panel_set(panel: dict[str, Any], pid: str, value: Any) -> None:
    """value None apaga o item do bloco panel:."""
    if pid in ("v_style", "v_elements"):
        st = dict(panel.get("style") or {})
        if pid == "v_style":
            st = {**({"elements": st["elements"]} if "elements" in st else {}), **(value or {})}
        elif value is None:
            st.pop("elements", None)
        else:
            st["elements"] = value
        if st:
            panel["style"] = st
        else:
            panel.pop("style", None)
    elif pid in PANEL_TEXT:
        text = dict(panel.get("text") or {})
        if value is None:
            text.pop(PANEL_TEXT[pid], None)
        else:
            text[PANEL_TEXT[pid]] = value
        if text:
            panel["text"] = text
        else:
            panel.pop("text", None)
    elif pid in PANEL_KEY:
        if value is None:
            panel.pop(PANEL_KEY[pid], None)
        else:
            panel[PANEL_KEY[pid]] = value


def _panel_subset(panel: dict[str, Any] | None, pids: list[str]) -> dict[str, Any] | None:
    out: dict[str, Any] = {}
    for pid in pids:
        if SECTION_OF.get(pid) == "visual":
            v = _panel_get(panel, pid)
            if v is not None:
                _panel_set(out, pid, _copy(v))
    return out or None


def _clip_extract(fields: dict[str, Any], meta: dict[str, Any], edl: dict[str, Any] | None, pid: str,
                  rest: bool = False) -> dict[str, Any]:
    """O que o item pid é neste corte (forma comparável e transportável)."""
    spec = CLIP_SPEC[pid]
    pres = fields.get("presentation") or {}
    out: dict[str, Any] = {}
    for k in spec.get("pres", []):
        if k in pres:
            out.setdefault("pres", {})[k] = _copy(pres[k])
    if pid == "c_style" and rest:
        # Chaves da presentation fora do catálogo (de versões futuras/antigas) viajam com o estilo: nada se perde.
        for k, v in pres.items():
            if k not in _KNOWN_PRES:
                out.setdefault("pres", {})[k] = _copy(v)
    ts = pres.get("textStyle") or {}
    for k in spec.get("text", []):
        if k in ts:
            out.setdefault("text", {})[k] = _copy(ts[k])
    for k in spec.get("fields", []):
        if k in fields:
            out.setdefault("fields", {})[k] = _copy(fields[k])
    for k in spec.get("meta", []):
        if k in meta:
            out.setdefault("meta", {})[k] = _copy(meta[k])
    if spec.get("edl") and edl:
        out["edl"] = {k: v for k, v in _copy(edl).items() if k != "sources"}
    return out


def _local_state(job: Path, clip: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    edl_f = ce.preview_dir(job, clip["id"]) / "edl.json"
    edl = read_json(edl_f) if edl_f.is_file() else None
    meta = {k: v for k, v in ce.load_meta(job, clip["id"]).items() if k not in META_SKIP}
    fields = {k: clip[k] for k in CLIP_FIELDS if k in clip}
    return fields, meta, edl


def _item_state(item: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    return item.get("fields") or {}, item.get("meta") or {}, item.get("edl")


def _item_parts(item: dict[str, Any], data: dict[str, Any]) -> list[str]:
    """Itens de corte presentes num corte do código (v1 traz tudo o que o corte tinha)."""
    declared = data.get("parts")
    fields, meta, edl = _item_state(item)
    out = []
    for pid in CLIP_SPEC:
        if declared is not None and pid not in declared:
            continue
        if _clip_extract(fields, meta, edl, pid, rest=True):
            out.append(pid)
    return out


# --------------------------------------------------------------------------- exportar

def _source_sha(plan: dict[str, Any], job: Path) -> str | None:
    sha = (plan.get("source") or {}).get("sha256")
    if sha:
        return sha
    f = job / "source.json"
    if f.is_file():
        return (read_json(f).get("source_identity") or {}).get("sha256")
    return None


def _preset_panel(job: Path) -> tuple[str, dict[str, Any] | None]:
    name = ce.load_preset(job).get("name", ce.DEFAULT_PRESET)
    path = ce.PRESETS_DIR / f"{name}.yaml"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    if ce.TEXT_MARKER not in text:
        return name, None
    block = yaml.safe_load(text.split(ce.TEXT_MARKER, 1)[1]) or {}
    return name, block.get("panel")


def _fonts_in(obj: Any, out: set[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and k.lower().endswith("font") and Path(v).suffix.lower() in ce.FONT_EXTS:
                out.add(v)
            else:
                _fonts_in(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _fonts_in(v, out)


def _tracked_fonts() -> set[str]:
    """Fontes que vêm com o ClipForge (versionadas no git): o outro computador já tem."""
    try:
        res = subprocess.run(["git", "ls-files", "public/fonts"], cwd=ce.REPO, capture_output=True, text=True, timeout=10)
        if res.returncode == 0:
            return {Path(line).relative_to("public/fonts").as_posix() for line in res.stdout.splitlines() if line}
    except Exception:
        pass
    return set()


def _image_file(job: Path, rel: str) -> Path | None:
    root = (job / "_trabalho" / "imagens").resolve()
    f = (job / rel).resolve()
    return f if root in f.parents and f.is_file() else None


def _exportable_clips(job: Path, plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in plan.get("clips", []) if c.get("status") != "withdrawn" and ce.is_dressed(job, c)]


def export_settings(job: Path, parts: list[str] | None = None, clips: list[str] | None = None) -> dict[str, Any]:
    """Monta o código com os itens marcados (parts; None = todos) dos cortes escolhidos (clips; None = todos)."""
    job = Path(job).resolve()
    pids = _clean_parts(parts)
    plan = read_json(ce._plan_path(job))
    name, panel = _preset_panel(job)
    local = _exportable_clips(job, plan)
    clip_pids = [p for p in pids if p in CLIP_SPEC]
    wanted = None if clips is None else set(clips)
    out_clips: dict[str, Any] = {}
    counts = {pid: 0 for pid in CLIP_SPEC}
    clip_rows = []
    for clip in local:
        fields, meta, edl = _local_state(job, clip)
        has = [pid for pid in CLIP_SPEC if _clip_extract(fields, meta, edl, pid, rest=True)]
        for pid in has:
            counts[pid] += 1
        clip_rows.append({"id": clip["id"], "title": clip.get("title", clip["id"]),
                          "rendered": clip.get("render_status") == "passed"})
        if (wanted is not None and clip["id"] not in wanted) or not clip_pids:
            continue
        item: dict[str, Any] = {"span": [clip.get("source_start_seconds"), clip.get("source_end_seconds")],
                                "fields": {"presentation": {}}, "meta": {}}
        for pid in clip_pids:
            got = _clip_extract(fields, meta, edl, pid, rest=True)
            for k, v in (got.get("pres") or {}).items():
                item["fields"]["presentation"][k] = v
            if got.get("text"):
                item["fields"]["presentation"].setdefault("textStyle", {}).update(got["text"])
            item["fields"].update(got.get("fields") or {})
            item["meta"].update(got.get("meta") or {})
            if "edl" in got:
                item["edl"] = got["edl"]
        out_clips[clip["id"]] = item
    panel_out = _panel_subset(panel, pids)
    # Imagens da tela dividida: os arquivos vão junto (o outro computador não tem a pasta _trabalho/imagens).
    images: dict[str, str] = {}
    img_skipped: list[str] = []
    img_total = 0
    if "c_images" in pids:
        for item in out_clips.values():
            for seg in (item["fields"]["presentation"].get("imageSegments") or []):
                rel = str(seg.get("src") or "")
                f = _image_file(job, rel)
                if not f or rel in images:
                    continue
                size = f.stat().st_size
                if img_total + size > MAX_IMAGE_BYTES:
                    img_skipped.append(rel)
                    continue
                img_total += size
                images[rel] = base64.b64encode(f.read_bytes()).decode("ascii")
    fonts: dict[str, str] = {}
    if "f_fonts" in pids:
        used: set[str] = set()
        _fonts_in(panel_out, used)
        _fonts_in({cid: c["fields"].get("presentation") for cid, c in out_clips.items()}, used)
        tracked = _tracked_fonts()
        total = 0
        for rel in sorted(used - tracked):
            if rel.startswith("google/"):
                continue  # Google Fonts: o outro PC baixa sozinho pelo caminho
            f = (FONTS_DIR / rel).resolve()
            if not f.is_file() or FONTS_DIR.resolve() not in f.parents:
                continue
            size = f.stat().st_size
            if total + size > MAX_FONT_BYTES:
                continue
            total += size
            fonts[rel] = base64.b64encode(f.read_bytes()).decode("ascii")
    data = {
        "app": "clipforge", "v": 2, "exported_at": ce._now(), "job": job.name,
        "source_sha256": _source_sha(plan, job), "parts": pids,
        "preset": {"name": name, "panel": panel_out},
        "clips": out_clips, "fonts": fonts, "images": images,
    }
    code = encode(data)
    available = {pid: (_panel_get(panel, pid) is not None) for pid in PART_IDS if SECTION_OF[pid] == "visual"}
    return {"code": code, "chars": len(code), "catalog": catalog(),
            "available": {**{p: int(v) for p, v in available.items()}, **counts, "f_fonts": 1},
            "clip_list": clip_rows,
            "summary": {"job": job.name, "preset": name, "visual": panel_out is not None, "clips": len(out_clips),
                        "parts": pids, "fonts": sorted(fonts), "images": len(images), "images_skipped": img_skipped,
                        "images_mb": round(img_total / 1e6, 1)}}


# --------------------------------------------------------------------------- importar

def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    inter = min(a1, b1) - max(a0, b0)
    return max(0.0, inter) / max(1e-6, min(a1 - a0, b1 - b0))


def _span(item: dict[str, Any]) -> tuple[float, float] | None:
    f = item.get("fields") or {}
    for a, b in ((f.get("source_start_seconds"), f.get("source_end_seconds")), tuple(item.get("span") or (None, None))):
        try:
            return float(a), float(b)
        except (TypeError, ValueError):
            continue
    return None


def _match(plan: dict[str, Any], clips: dict[str, Any]) -> dict[str, str]:
    """id do código → id deste lote: o mesmo id; senão, o corte daqui que cobre o mesmo trecho do vídeo."""
    local = [c for c in plan.get("clips", []) if c.get("status") != "withdrawn"]
    ids = {c["id"] for c in local}
    out: dict[str, str] = {}
    used: set[str] = set()
    for cid in clips:
        if cid in ids:
            out[cid] = cid
            used.add(cid)
    for cid, item in clips.items():
        if cid in out:
            continue
        sp = _span(item)
        if not sp:
            continue
        best, score = None, 0.6
        for c in local:
            if c["id"] in used:
                continue
            s = _overlap(sp[0], sp[1], float(c["source_start_seconds"]), float(c["source_end_seconds"]))
            if s > score:
                best, score = c["id"], s
        if best:
            out[cid] = best
            used.add(best)
    return out


def _available(data: dict[str, Any]) -> dict[str, int]:
    """Itens que vieram no código: visual (1/0), cortes (quantos trazem), fontes."""
    panel = (data.get("preset") or {}).get("panel")
    declared = data.get("parts")
    out: dict[str, int] = {}
    for pid in PART_IDS:
        if declared is not None and pid not in declared:
            out[pid] = 0
        elif SECTION_OF[pid] == "visual":
            out[pid] = int(_panel_get(panel, pid) is not None)
        elif pid == "f_fonts":
            out[pid] = len(data.get("fonts") or {})
        else:
            out[pid] = 0
    for item in (data.get("clips") or {}).values():
        for pid in _item_parts(item, data):
            out[pid] += 1
    return out


def _changed_parts(job: Path, clip: dict[str, Any], item: dict[str, Any], pids: list[str], data: dict[str, Any]) -> list[str]:
    present = set(_item_parts(item, data))
    lf, lm, le = _local_state(job, clip)
    nf, nm, ne = _item_state(item)
    out = []
    for pid in pids:
        if pid not in present:
            continue
        cur = _clip_extract(lf, lm, le, pid, rest=True)
        new = _clip_extract(nf, nm, ne, pid, rest=True)
        if pid == "c_style":  # chaves fora do catálogo só contam quando vieram no código
            extra = set((new.get("pres") or {})) - set(CLIP_SPEC["c_style"]["pres"])
            cur["pres"] = {k: v for k, v in (cur.get("pres") or {}).items() if k in CLIP_SPEC["c_style"]["pres"] or k in extra}
            if not cur["pres"]:
                cur.pop("pres")
        if json.dumps(cur, sort_keys=True) != json.dumps(new, sort_keys=True):
            out.append(pid)
    return out


def inspect_settings(job: Path, code: str, parts: list[str] | None = None) -> dict[str, Any]:
    """O que o código traz e o que mudaria neste lote com os itens marcados (antes de importar)."""
    job = Path(job).resolve()
    data = decode(code)
    plan = read_json(ce._plan_path(job))
    same = bool(data.get("source_sha256")) and data.get("source_sha256") == _source_sha(plan, job)
    clips = data.get("clips") or {}
    avail = _available(data)
    pids = [p for p in _clean_parts(parts) if avail.get(p)]
    clip_pids = [p for p in pids if p in CLIP_SPEC]
    rows = []
    if same:
        by_id = {c["id"]: c for c in plan.get("clips", [])}
        for src, dst in _match(plan, clips).items():
            c = by_id[dst]
            changed = _changed_parts(job, c, clips[src], clip_pids, data) if ce.is_dressed(job, c) else []
            if not ce.is_dressed(job, c):
                state = "nao_preparado"
            elif not changed:
                state = "igual"
            elif c.get("render_status") == "passed":
                state = "renderizado"
            else:
                state = "muda"
            rows.append({"from": src, "id": dst, "title": c.get("title", dst), "state": state, "parts": changed})
    missing_fonts = [f for f in (data.get("fonts") or {}) if not (FONTS_DIR / f).is_file()]
    return {
        "job": data.get("job"), "exported_at": data.get("exported_at"), "same_source": same, "version": data.get("v", 1),
        "preset": (data.get("preset") or {}).get("name"), "visual": any(avail[p] for p in PART_IDS if SECTION_OF[p] == "visual"),
        "catalog": catalog(), "available": avail,
        "clips_in_code": len(clips), "clips": rows,
        "change": sum(r["state"] == "muda" for r in rows),
        "rendered": sum(r["state"] == "renderizado" for r in rows),
        "fonts": sorted(data.get("fonts") or {}), "new_fonts": missing_fonts,
        "images": len(data.get("images") or {}),
    }


def _install_fonts(fonts: dict[str, str]) -> list[str]:
    added = []
    root = FONTS_DIR.resolve()
    for rel, b64 in fonts.items():
        target = (root / rel).resolve()
        if root not in target.parents or target.suffix.lower() not in ce.FONT_EXTS or target.is_file():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(b64))
        added.append(rel)
    return added


def _install_images(job: Path, images: dict[str, str]) -> list[str]:
    root = (job / "_trabalho" / "imagens").resolve()
    added = []
    for rel, b64 in images.items():
        target = (job / rel).resolve()
        if root not in target.parents or target.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
            continue
        if not target.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(base64.b64decode(b64))
            added.append(rel)
    return added


def _write_preset_panel(job: Path, name: str, imported: dict[str, Any] | None, pids: list[str]) -> Path:
    """Aplica os itens marcados do visual sobre o bloco panel: atual (o resto fica). Guarda uma cópia do preset antes."""
    path = ce.PRESETS_DIR / f"{name}.yaml"
    if not path.is_file():
        # Preset que não existe neste computador: o visual vai para o preset deste lote.
        name = ce.load_preset(job).get("name", ce.DEFAULT_PRESET)
        path = ce.PRESETS_DIR / f"{name}.yaml"
    text = path.read_text(encoding="utf-8")
    backup = ce.work(job, "importacoes") / f"{path.stem}-antes-{time.strftime('%Y%m%d-%H%M%S')}.yaml"
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.write_text(text, encoding="utf-8")
    raw = text.split(ce.TEXT_MARKER)[0]
    cur = (yaml.safe_load(text.split(ce.TEXT_MARKER, 1)[1]) or {}).get("panel") if ce.TEXT_MARKER in text else None
    panel = _copy(cur or {})
    for pid in pids:
        _panel_set(panel, pid, _copy(_panel_get(imported, pid)) if _panel_get(imported, pid) is not None else None)
    block = yaml.safe_dump({"panel": panel}, allow_unicode=True, sort_keys=False, default_flow_style=False)
    path.write_text(raw.rstrip() + "\n\n" + ce.TEXT_MARKER + "\n" + block, encoding="utf-8")
    return path


def _apply_clip(job: Path, cid: str, item: dict[str, Any], pids: list[str]) -> None:
    """Cada item marcado substitui só aquele item no corte (o que o código não traz naquele item é apagado)."""
    nf, nm, ne = _item_state(item)
    new_parts = {pid: _clip_extract(nf, nm, ne, pid, rest=True) for pid in pids}
    plan_path = ce._plan_path(job)
    with ce._wait_lock(plan_path.with_suffix(".lock")):
        plan = read_json(plan_path)
        clip = ce._clip(plan, cid)
        pres = clip.setdefault("presentation", {})
        ts = dict(pres.get("textStyle") or {})
        for pid, got in new_parts.items():
            spec = CLIP_SPEC[pid]
            for k in spec.get("pres", []):
                if k in (got.get("pres") or {}):
                    pres[k] = got["pres"][k]
                else:
                    pres.pop(k, None)
            if pid == "c_style":
                for k, v in (got.get("pres") or {}).items():
                    if k not in _KNOWN_PRES:
                        pres[k] = v
            for k in spec.get("text", []):
                if k in (got.get("text") or {}):
                    ts[k] = got["text"][k]
                else:
                    ts.pop(k, None)
            for k, v in (got.get("fields") or {}).items():
                clip[k] = v
        if ts:
            pres["textStyle"] = ts
        else:
            pres.pop("textStyle", None)
        # Espaço sem fala das emendas (J/L) para os trechos que ficam valendo depois da importação.
        edl_new = (new_parts.get("c_edges") or {}).get("edl")
        ce._refresh_join_room(job, pres, (edl_new or ce.load_edl(job, clip)).get("ranges") or [])
        technical = set(pids) <= TECHNICAL_PARTS
        if not (technical and ce._keep_approval(plan, clip)):
            ce._invalidate_approval(clip)
            ce._refresh_editorial_approval(plan, clip, "Ajustes importados de outro computador no painel.")
        ce.Gatekeeper().validator.validate(plan)
        write_json(plan_path, plan)
    pdir = ce.preview_dir(job, cid)
    pdir.mkdir(parents=True, exist_ok=True)
    edges = new_parts.get("c_edges") or {}
    if edges.get("edl"):
        write_json(pdir / "edl.json", {**edges["edl"], "sources": {"main": str(ce.source_path(job, plan))}})
    meta = ce.load_meta(job, cid)
    for pid, got in new_parts.items():
        for k in CLIP_SPEC[pid].get("meta", []):
            if k in (got.get("meta") or {}):
                meta[k] = got["meta"][k]
            else:
                meta.pop(k, None)
    meta["edited_at"] = ce._now()
    ce.save_meta(job, cid, meta)
    ce.rebuild_derived(job, plan, clip, ce.load_edl(job, clip))


def import_settings(job: Path, code: str, *, visual: bool = True, clips: bool = True,
                    visual_all: bool = False, parts: list[str] | None = None,
                    only: list[str] | None = None) -> dict[str, Any]:
    """Aplica os itens marcados (parts; None = tudo o que veio) do código: fontes, visual padrão do projeto e os
    ajustes dos cortes que combinam (only = ids do código a importar; None = todos). Cortes renderizados ficam como
    estão (reabrir antes). Um Ctrl+Z desfaz a importação dos cortes; o preset anterior fica salvo em
    _trabalho/importacoes."""
    job = Path(job).resolve()
    data = decode(code)
    pids = _clean_parts(parts)
    if not visual:
        pids = [p for p in pids if SECTION_OF[p] != "visual"]
    if not clips:
        pids = [p for p in pids if p not in CLIP_SPEC]
    info = inspect_settings(job, code, pids)
    avail = info["available"]
    pids = [p for p in pids if avail.get(p)]
    result: dict[str, Any] = {"ok": True, "fonts": [], "images": [], "preset": None, "preset_backup": None,
                              "clips": [], "visual_all": [], "parts": pids}
    if "f_fonts" in pids:
        result["fonts"] = _install_fonts(data.get("fonts") or {})
    preset = data.get("preset") or {}
    vis = [p for p in pids if SECTION_OF[p] == "visual"]
    if vis:
        path = _write_preset_panel(job, str(preset.get("name") or ce.DEFAULT_PRESET), preset.get("panel"), vis)
        result["preset"] = str(path)
    clip_pids = [p for p in pids if p in CLIP_SPEC]
    if clip_pids and info["same_source"]:
        todo = [r for r in info["clips"] if r["state"] == "muda" and (only is None or r["from"] in only)]
        if todo:
            if "c_images" in clip_pids:
                result["images"] = _install_images(job, data.get("images") or {})
            snaps = ce.history_record(job, [r["id"] for r in todo], "importação")
            for r in todo:
                _apply_clip(job, r["id"], data["clips"][r["from"]], r["parts"])
                result["clips"].append(r["id"])
            ce.history_commit(job, snaps)
    if visual_all and vis:
        _, merged = _preset_panel(job)
        result["visual_all"] = apply_panel_visual(job, merged or {})
    result["skipped_rendered"] = info["rendered"] if clip_pids else 0
    return result


def apply_panel_visual(job: Path, panel: dict[str, Any]) -> list[str]:
    """Usa o visual do código em todos os cortes deste lote que não estão renderizados (vídeo diferente)."""
    plan = read_json(ce._plan_path(job))
    targets = [c["id"] for c in plan.get("clips", [])
               if c.get("status") != "withdrawn" and c.get("render_status") != "passed" and ce.is_dressed(job, c)]
    if not targets:
        return []
    src = {
        "style": {**{"edit": "limpa", "headline": "realce", "captions": "karaoke", "accent": "#ff7713", "elements": {}},
                  **(panel.get("style") or {})},
        "textStyle": panel.get("text") or {},
        "label": panel.get("label"),
        "joins": panel.get("joins") or {},
        "zoom": panel.get("zoom") or {},
        "transitions": ce.transition_rule(panel.get("transitions")),
    }
    snaps = ce.history_record(job, targets, "visual importado")
    done = ce.apply_visual(job, src, targets)
    ce.history_commit(job, snaps)
    return done
