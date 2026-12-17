"""Imagens da tela dividida e transições escolhidas pela IA, aplicadas sem LLM (opção da execução no briefing).

O briefing liga por execução: `"imagens": "auto"` e/ou `"transicoes": "auto"` (padrão "nao"). Com imagens=auto o
redator criativo propõe, por corte, de 0 a 3 momentos de imagem (`images` na resposta do criativo; ficam em
_trabalho/curadoria/imagens-propostas.json). Depois do dress o `next` roda este passo sozinho:

- cada proposta: acha a frase na transcrição do corte (sem ligar para pontuação, maiúsculas e acentos), pega o
  tempo de fonte, busca nas fontes prontas (media_search), baixa a primeira candidata boa e grava em
  presentation.imageSegments. Frase fora do corte editado, sem resultado, sem internet: pula e vira aviso.
- transicoes=auto: corte sem transições escolhidas recebe flash com som nas imagens e trocas de câmera.

Idempotente: o que já foi tentado fica em _trabalho/imagens-auto.json e uma imagem já posta (id auto-<chave>) não
entra de novo. Nunca derruba o pipeline e não mexe na aprovação (o passo só toca cortes ainda não aprovados).

Uso: clipforge auto-media --job-dir <job>   (= python -m clipforge.auto_media)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from .evidence import bounds, text_tokens
from .jobpaths import work
from .runtime import read_json, write_json

OPTIONS = ("nao", "auto")
LAYOUTS = ("top", "bottom", "full")
MAX_PER_CLIP = 3
AUTO_TRANSITIONS: dict[str, Any] = {"effect": "flash", "sound": "auto", "volume": 35,
                                    "at": {"images": True, "cameras": True, "cuts": False}}


# --- briefing e propostas ---------------------------------------------------------------------------------------

def options(job: Path) -> dict[str, str]:
    f = Path(job) / "briefing.json"
    b = read_json(f) if f.is_file() else {}
    return {k: (b.get(k) if b.get(k) in OPTIONS else "nao") for k in ("imagens", "transicoes")}


def briefing_errors(data: dict[str, Any]) -> list[str]:
    return [f"'{k}' deve ser nao ou auto" for k in ("imagens", "transicoes")
            if k in data and data[k] not in OPTIONS]


def proposals_file(job: Path) -> Path:
    return work(job, "curadoria/imagens-propostas.json")


def state_file(job: Path) -> Path:
    return work(job, "imagens-auto.json")


def _queries(busca: Any) -> list[str]:
    raw = [busca] if isinstance(busca, str) else (busca if isinstance(busca, list) else [])
    out = [" ".join(str(q).split())[:120] for q in raw if isinstance(q, str) and q.strip()]
    return list(dict.fromkeys(out))[:3]


def clean_proposals(raw: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """Valida o campo `images` de um item do criativo. Devolve (propostas válidas, problemas).

    Imagem é opcional: um item inválido sai sozinho (vira aviso) e nunca segura o corte na curadoria."""
    if raw is None:
        return [], []
    if not isinstance(raw, list):
        return [], ["images deve ser uma lista (pode ser vazia); ignorado"]
    out, problems = [], []
    if len(raw) > MAX_PER_CLIP:
        problems.append(f"images aceita no máximo {MAX_PER_CLIP} momentos; fiquei com os {MAX_PER_CLIP} primeiros")
    for i, it in enumerate(raw[:MAX_PER_CLIP]):
        errs: list[str] = []
        if not isinstance(it, dict):
            problems.append(f"images[{i}] deve ser um objeto; ignorado")
            continue
        frase = " ".join(str(it.get("frase") or "").split())
        n = len(text_tokens(frase))
        if not 3 <= n <= 8:
            errs.append(f"images[{i}].frase: use de 3 a 8 palavras literais da fala (veio {n})")
        qs = _queries(it.get("busca"))
        if not qs:
            errs.append(f"images[{i}].busca: escreva o que procurar")
        pos = it.get("posicao", "top")
        if pos not in LAYOUTS:
            errs.append(f"images[{i}].posicao deve ser top, bottom ou full")
        dur = it.get("dur", 3)
        if isinstance(dur, bool) or not isinstance(dur, (int, float)) or not 2 <= float(dur) <= 5:
            errs.append(f"images[{i}].dur: de 2 a 5 segundos")
        if errs:
            problems += [e + "; ignorado" for e in errs]
        else:
            out.append({"frase": frase, "busca": qs, "posicao": pos, "dur": round(float(dur), 2)})
    return out, problems


def save_proposals(job: Path, by_clip: dict[str, list[dict[str, Any]]]) -> None:
    if not by_clip:
        return
    f = proposals_file(job)
    cur = read_json(f) if f.is_file() else {}
    cur.update(by_clip)
    f.parent.mkdir(parents=True, exist_ok=True)
    write_json(f, cur)


def key_of(p: dict[str, Any]) -> str:
    raw = json.dumps([" ".join(text_tokens(p["frase"])), p["busca"], p["posicao"], p["dur"]], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]


def _safe_key(p: Any) -> str | None:
    try:
        return key_of(p)
    except (KeyError, TypeError, AttributeError):
        return None


# --- estado -----------------------------------------------------------------------------------------------------

def _load(f: Path) -> dict[str, Any]:
    try:
        return read_json(f) if f.is_file() else {}
    except (OSError, ValueError):
        return {}


def _targets(job: Path) -> list[dict[str, Any]]:
    f = Path(job) / "edit-plan.json"
    if not f.is_file():
        return []
    return [c for c in read_json(f).get("clips", [])
            if c.get("status") != "withdrawn" and c.get("curation_status") == "passed"
            and c.get("human_decision") != "approved"]


def pending(job: Path) -> dict[str, Any]:
    """O que falta aplicar: {"imagens": {cid: [chaves]}, "transicoes": [cids]} (vazio se nada ou opção desligada)."""
    opts = options(job)
    if opts == {"imagens": "nao", "transicoes": "nao"}:
        return {}
    st = _load(state_file(job))
    props = _load(proposals_file(job)) if opts["imagens"] == "auto" else {}
    out: dict[str, Any] = {}
    for c in _targets(job):
        tried = set((st.get("tentadas") or {}).get(c["id"]) or [])
        keys = [k for k in (_safe_key(p) for p in props.get(c["id"]) or []) if k]
        keys = [k for k in keys if k not in tried]
        if keys:
            out.setdefault("imagens", {})[c["id"]] = keys
        if opts["transicoes"] == "auto" and c["id"] not in (st.get("transicoes") or []):
            out.setdefault("transicoes", []).append(c["id"])
    return out


def warnings(job: Path) -> list[str]:
    return list(_load(state_file(job)).get("avisos") or [])


# --- achar a frase e escolher a imagem --------------------------------------------------------------------------

def find_phrase(transcript: dict[str, Any], start: float, end: float, phrase: str) -> float | None:
    """Tempo de fonte da 1ª palavra da frase dentro de [start, end]. Tolera pontuação, maiúsculas e acentos,
    e palavras partidas ou juntas de forma diferente na transcrição (compara token a token)."""
    want = text_tokens(phrase)
    if not want:
        return None
    toks: list[tuple[str, float]] = []
    for seg in transcript.get("segments", []):
        for w in seg.get("words") or []:
            ws, _ = bounds(w)
            if ws is None or ws < start - 0.05 or ws > end:
                continue
            for t in text_tokens(str(w.get("word", w.get("text", "")))):
                toks.append((t, float(ws)))
    toks.sort(key=lambda x: x[1])
    n = len(want)
    for i in range(len(toks) - n + 1):
        if all(toks[i + k][0] == want[k] for k in range(n)):
            return toks[i][1]
    return None


def pick_candidate(items: list[dict[str, Any]], layout: str) -> list[dict[str, Any]]:
    """Candidatas na ordem de preferência: sem SVG, largura >= 800 quando informada, paisagem para top/bottom."""
    def svg(it: dict[str, Any]) -> bool:
        u = str(it.get("url") or "").lower().split("?")[0]
        return u.endswith(".svg") or "svg" in str(it.get("mime") or "").lower()

    def num(v: Any) -> float | None:
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    good = []
    for it in items:
        if not it.get("url") or svg(it):
            continue
        w, h = num(it.get("width")), num(it.get("height"))
        if w is not None and w < 800:
            continue
        landscape = w is not None and h is not None and w > h
        portrait = w is not None and h is not None and h > w
        rank = 0 if layout == "full" else (0 if landscape else (2 if portrait else 1))
        good.append((rank, len(good), it))
    return [it for _, _, it in sorted(good, key=lambda x: (x[0], x[1]))]


# --- aplicar ----------------------------------------------------------------------------------------------------

def _apply_image(job: Path, clip: dict[str, Any], p: dict[str, Any], key: str, transcript: dict[str, Any],
                 workspace: Path) -> str | None:
    """Põe uma proposta no corte. Devolve None se entrou (ou já estava), ou o aviso do motivo de ter pulado."""
    from . import clip_editor as ce
    from .media_search import download_image, search_candidates
    from .transitions import out_to_src, src_to_out

    cid = clip["id"]
    seg_id = f"auto-{key}"
    if any(x.get("id") == seg_id for x in (clip.get("presentation") or {}).get("imageSegments") or []):
        return None
    ranges = ce.load_edl(job, clip)["ranges"]
    if not ranges:
        return f"{cid}: sem trechos no corte editado"
    t = find_phrase(transcript, float(ranges[0]["start"]), float(ranges[-1]["end"]), p["frase"])
    if t is None:
        return f"{cid}: frase \"{p['frase']}\" não está na fala do corte; imagem pulada"
    o0 = src_to_out(ranges, t)
    if o0 is None:
        return f"{cid}: frase \"{p['frase']}\" caiu num trecho cortado; imagem pulada"
    total = sum(float(r["end"]) - float(r["start"]) for r in ranges)
    o0 = max(0.0, o0 - 0.1)
    o1 = min(total, o0 + float(p["dur"]))
    if o1 - o0 < 1.0:
        return f"{cid}: frase \"{p['frase']}\" fica no fim do corte, sem tempo para a imagem; pulada"
    a, b = out_to_src(ranges, o0), out_to_src(ranges, o1)
    if ce.image_overlaps(clip, a, b):
        return f"{cid}: já há uma imagem em \"{p['frase']}\"; a proposta foi pulada"
    errors: list[str] = []
    for q in p["busca"]:
        try:
            found = search_candidates(q, count=6, orientation=None if p["posicao"] == "full" else "landscape",
                                      workspace=workspace)
        except Exception as err:  # noqa: BLE001 - sem internet ou fonte fora do ar
            errors.append(f"{q}: {str(err)[:80]}")
            continue
        errors += [f"{q} ({s}): {e[:60]}" for s, e in (found.get("errors") or {}).items()]
        for item in pick_candidate(found.get("items") or [], p["posicao"])[:3]:
            try:
                tag = hashlib.sha1(str(item["url"]).encode()).hexdigest()[:10]
                path = download_image(item, ce.image_dir(job, cid) / f"img-{tag}", workspace=workspace)
            except Exception as err:  # noqa: BLE001
                errors.append(f"download: {str(err)[:80]}")
                continue
            seg = ce.image_segment(job, path, item, a, b, p["posicao"], q, seg_id=seg_id)
            if ce.insert_image_segment(job, cid, seg, replace=False, user_edit=False) is None:
                return f"{cid}: já há uma imagem em \"{p['frase']}\"; a proposta foi pulada"
            return None
    why = "; ".join(errors[:2]) or "nenhuma imagem boa encontrada"
    return f"{cid}: sem imagem para \"{' / '.join(p['busca'])}\" ({why}); pulada"


def apply(job: Path, *, workspace: Path | None = None) -> dict[str, Any]:
    """Aplica o que falta (imagens e transições). Nunca lança: problemas viram avisos."""
    from . import clip_editor as ce

    job = Path(job).resolve()
    workspace = workspace or ce.REPO
    todo = pending(job)
    st = _load(state_file(job))
    tried = st.setdefault("tentadas", {})
    trans_done = st.setdefault("transicoes", [])
    avisos = st.setdefault("avisos", [])
    applied, warned = [], []
    props = _load(proposals_file(job))
    transcript = None
    for cid, keys in (todo.get("imagens") or {}).items():
        for p in props.get(cid) or []:
            k = _safe_key(p)
            if k is None or k not in keys:
                continue
            try:
                if transcript is None:
                    transcript = read_json(job / "transcript.json")
                clip = ce._clip(read_json(job / "edit-plan.json"), cid)
                msg = _apply_image(job, clip, p, k, transcript, workspace)
            except Exception as err:  # noqa: BLE001 - nunca derruba o pipeline
                msg = f"{cid}: imagem \"{p.get('frase')}\" não entrou ({str(err)[:120]})"
            tried.setdefault(cid, []).append(k)
            if msg:
                warned.append(msg)
                avisos.append(msg)
            else:
                applied.append({"clip": cid, "frase": p["frase"]})
    for cid in todo.get("transicoes") or []:
        try:
            clip = ce._clip(read_json(job / "edit-plan.json"), cid)
            if not (clip.get("presentation") or {}).get("transitions"):
                ce.save_clip(job, cid, presentation={"transitions": {**AUTO_TRANSITIONS, "marks": []}}, user_edit=False)
        except Exception as err:  # noqa: BLE001
            msg = f"{cid}: transições não entraram ({str(err)[:120]})"
            warned.append(msg)
            avisos.append(msg)
        trans_done.append(cid)
    st["avisos"] = avisos[-60:]
    f = state_file(job)
    f.parent.mkdir(parents=True, exist_ok=True)
    write_json(f, st)
    return {"ok": True, "imagens": applied, "transicoes": todo.get("transicoes") or [], "avisos": warned}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m clipforge.auto_media", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--job-dir", type=Path, required=True)
    args = ap.parse_args(argv)
    print(json.dumps(apply(args.job_dir), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
