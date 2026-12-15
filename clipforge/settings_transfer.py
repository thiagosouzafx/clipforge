"""Exportar e importar os ajustes do painel como um texto para copiar e colar em outro computador.

O código leva:
- o visual padrão do projeto (bloco panel: do preset, o "Salvar como padrão do projeto");
- os ajustes de cada corte do lote: bordas e trechos (edl), hook, ênfases, frases, capa, estilo, fontes, cores,
  movimento, zoom, emendas, pausas, palavras corrigidas e ocultas;
- as fontes usadas que não vêm com o ClipForge (as que ficam fora do git, como as compradas).

Os cortes só são importados num lote do mesmo vídeo (mesmo sha256 da fonte): por id e, se a curadoria do outro
computador deu outros ids, pelo trecho do vídeo que o corte cobre. Num vídeo diferente vale só o visual.
Imagens inseridas nos cortes não vão no código (seriam grandes demais para copiar e colar).
"""

from __future__ import annotations

import base64
import json
import subprocess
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


# --------------------------------------------------------------------------- exportar

def _fields(clip: dict[str, Any]) -> dict[str, Any]:
    out = {k: json.loads(json.dumps(clip[k])) for k in CLIP_FIELDS if k in clip}
    if isinstance(out.get("presentation"), dict):
        out["presentation"].pop("assets_sha256", None)  # assinatura dos assets deste computador
    return out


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


def export_settings(job: Path) -> dict[str, Any]:
    job = Path(job).resolve()
    plan = read_json(ce._plan_path(job))
    name, panel = _preset_panel(job)
    clips: dict[str, Any] = {}
    for clip in plan.get("clips", []):
        if clip.get("status") == "withdrawn" or not ce.is_dressed(job, clip):
            continue
        edl_f = ce.preview_dir(job, clip["id"]) / "edl.json"
        edl = read_json(edl_f) if edl_f.is_file() else None
        if edl:
            edl.pop("sources", None)
        meta = {k: v for k, v in ce.load_meta(job, clip["id"]).items() if k not in META_SKIP}
        clips[clip["id"]] = {"fields": _fields(clip), "edl": edl, "meta": meta}
    used: set[str] = set()
    _fonts_in(panel, used)
    _fonts_in({cid: c["fields"].get("presentation") for cid, c in clips.items()}, used)
    tracked = _tracked_fonts()
    fonts: dict[str, str] = {}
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
        "app": "clipforge", "v": 1, "exported_at": ce._now(), "job": job.name,
        "source_sha256": _source_sha(plan, job),
        "preset": {"name": name, "panel": panel},
        "clips": clips, "fonts": fonts,
    }
    code = encode(data)
    return {"code": code, "chars": len(code), "summary": {
        "job": job.name, "preset": name, "visual": panel is not None, "clips": len(clips), "fonts": sorted(fonts)}}


# --------------------------------------------------------------------------- importar

def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    inter = min(a1, b1) - max(a0, b0)
    return max(0.0, inter) / max(1e-6, min(a1 - a0, b1 - b0))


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
        f = item.get("fields") or {}
        try:
            a0, a1 = float(f["source_start_seconds"]), float(f["source_end_seconds"])
        except (KeyError, TypeError, ValueError):
            continue
        best, score = None, 0.6
        for c in local:
            if c["id"] in used:
                continue
            s = _overlap(a0, a1, float(c["source_start_seconds"]), float(c["source_end_seconds"]))
            if s > score:
                best, score = c["id"], s
        if best:
            out[cid] = best
            used.add(best)
    return out


def _differs(job: Path, clip: dict[str, Any], item: dict[str, Any]) -> bool:
    cur_edl_f = ce.preview_dir(job, clip["id"]) / "edl.json"
    cur_edl = read_json(cur_edl_f) if cur_edl_f.is_file() else {}
    cur_edl.pop("sources", None)
    cur_meta = {k: v for k, v in ce.load_meta(job, clip["id"]).items() if k not in META_SKIP}
    mine = _fields(clip)
    cur = [{k: mine.get(k) for k in item.get("fields", {})}, cur_edl, cur_meta]
    new = [item.get("fields", {}), item.get("edl") or cur_edl, item.get("meta") or {}]
    return json.dumps(cur, sort_keys=True) != json.dumps(new, sort_keys=True)


def inspect_settings(job: Path, code: str) -> dict[str, Any]:
    """O que o código traz e o que mudaria neste lote (antes de importar)."""
    job = Path(job).resolve()
    data = decode(code)
    plan = read_json(ce._plan_path(job))
    same = bool(data.get("source_sha256")) and data.get("source_sha256") == _source_sha(plan, job)
    clips = data.get("clips") or {}
    rows = []
    if same:
        by_id = {c["id"]: c for c in plan.get("clips", [])}
        for src, dst in _match(plan, clips).items():
            c = by_id[dst]
            if not ce.is_dressed(job, c):
                state = "nao_preparado"
            elif not _differs(job, c, clips[src]):
                state = "igual"
            elif c.get("render_status") == "passed":
                state = "renderizado"
            else:
                state = "muda"
            rows.append({"from": src, "id": dst, "title": c.get("title", dst), "state": state})
    missing_fonts = [f for f in (data.get("fonts") or {}) if not (FONTS_DIR / f).is_file()]
    return {
        "job": data.get("job"), "exported_at": data.get("exported_at"), "same_source": same,
        "preset": (data.get("preset") or {}).get("name"), "visual": bool((data.get("preset") or {}).get("panel")),
        "clips_in_code": len(clips), "clips": rows,
        "change": sum(r["state"] == "muda" for r in rows),
        "rendered": sum(r["state"] == "renderizado" for r in rows),
        "fonts": sorted(data.get("fonts") or {}), "new_fonts": missing_fonts,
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


def _write_preset_panel(job: Path, name: str, panel: dict[str, Any]) -> Path:
    path = ce.PRESETS_DIR / f"{name}.yaml"
    if not path.is_file():
        # Preset que não existe neste computador: o visual vai para o preset deste lote.
        path = ce.PRESETS_DIR / f"{ce.load_preset(job).get('name', ce.DEFAULT_PRESET)}.yaml"
    raw = path.read_text(encoding="utf-8").split(ce.TEXT_MARKER)[0]
    block = yaml.safe_dump({"panel": panel}, allow_unicode=True, sort_keys=False, default_flow_style=False)
    path.write_text(raw.rstrip() + "\n\n" + ce.TEXT_MARKER + "\n" + block, encoding="utf-8")
    return path


def _apply_clip(job: Path, cid: str, item: dict[str, Any]) -> None:
    plan_path = ce._plan_path(job)
    with ce._wait_lock(plan_path.with_suffix(".lock")):
        plan = read_json(plan_path)
        clip = ce._clip(plan, cid)
        local_sig = (clip.get("presentation") or {}).get("assets_sha256")
        for k, v in (item.get("fields") or {}).items():
            if k in CLIP_FIELDS:
                clip[k] = json.loads(json.dumps(v))
        # Assinatura dos assets preparados é deste computador: a importada não vale aqui.
        pres = clip.setdefault("presentation", {})
        pres.pop("assets_sha256", None)
        if local_sig:
            pres["assets_sha256"] = local_sig
        ce._invalidate_approval(clip)
        ce._refresh_editorial_approval(plan, clip, "Ajustes importados de outro computador no painel.")
        ce.Gatekeeper().validator.validate(plan)
        write_json(plan_path, plan)
    pdir = ce.preview_dir(job, cid)
    pdir.mkdir(parents=True, exist_ok=True)
    if item.get("edl"):
        edl = {**item["edl"], "sources": {"main": str(ce.source_path(job, plan))}}
        write_json(pdir / "edl.json", edl)
    old = ce.load_meta(job, cid)
    meta = {**{k: v for k, v in old.items() if k in META_SKIP}, **(item.get("meta") or {})}
    meta["edited_at"] = ce._now()
    ce.save_meta(job, cid, meta)
    ce.rebuild_derived(job, plan, clip, ce.load_edl(job, clip))


def import_settings(job: Path, code: str, *, visual: bool = True, clips: bool = True,
                    visual_all: bool = False) -> dict[str, Any]:
    """Aplica o código: fontes que faltam, visual padrão do projeto e os ajustes dos cortes que combinam.
    Cortes renderizados ficam como estão (reabrir antes). Um Ctrl+Z desfaz a importação dos cortes."""
    job = Path(job).resolve()
    data = decode(code)
    info = inspect_settings(job, code)
    result: dict[str, Any] = {"ok": True, "fonts": _install_fonts(data.get("fonts") or {}), "preset": None,
                              "clips": [], "visual_all": []}
    preset = data.get("preset") or {}
    if visual and preset.get("panel"):
        result["preset"] = str(_write_preset_panel(job, str(preset.get("name") or ce.DEFAULT_PRESET), preset["panel"]))
    if clips and info["same_source"]:
        todo = [r for r in info["clips"] if r["state"] == "muda"]
        if todo:
            snaps = ce.history_record(job, [r["id"] for r in todo], "importação")
            for r in todo:
                _apply_clip(job, r["id"], data["clips"][r["from"]])
                result["clips"].append(r["id"])
            ce.history_commit(job, snaps)
    if visual_all and preset.get("panel"):
        result["visual_all"] = apply_panel_visual(job, preset["panel"])
    result["skipped_rendered"] = info["rendered"] if clips else 0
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
    }
    snaps = ce.history_record(job, targets, "visual importado")
    done = ce.apply_visual(job, src, targets)
    ce.history_commit(job, snaps)
    return done
