"""Monta o edit-plan.json a partir das saídas dos curadores, sem a LLM escrever JSON grande à mão.

A LLM (ou o subagente curador) só devolve listas curtas com os campos editoriais; este comando faz o resto:
IDs, versões, schema, citação da transcrição, snap acústico das bordas, encadeamento dos pareceres A→B→C
(`continued_by`), resolução das palavras de ênfase para (segmento, índice) e conversão de segundos em frames.

    python -m clipforge.curate init     --job-dir <job> --candidates A-parte1.json --candidates A-parte2.json [--mode natural --min 20 --max 75]
    python -m clipforge.curate review   --job-dir <job> --role B --reviewer-id <id> --verdicts pareceres-b.json
    python -m clipforge.curate creative --job-dir <job> --from criativo.json
    python -m clipforge.curate status   --job-dir <job>
    python -m clipforge.curate briefing --job-dir <job> --from briefing.json

Formatos (todos os tempos em segundos da FONTE, exceto onde indicado):

candidatos.json (papel A + autores de destaque)
    [{"title": "O machado emprestado vai voltar a flutuar", "start": 1417.6, "end": 1478.9,
      "hook": "Porque era um machado emprestado.", "central_idea": "...", "ending": "o machado vai voltar a flutuar.",
      "reviewer_id": "<id do subagente>", "highlight": "reporter|narrador|provocador" (só nos 3 destaques)}]

pareceres-<B|C>.json
    [{"id": "clip-03-machado-emprestado", "status": "passa|revisar|rejeitar", "note": "1 frase",
      "start": 1416.9, "end": 1480.2}]          # start/end só se o revisor mudar a borda

criativo.json (depois de C)
    [{"id": "clip-03-...", "title": "...", "hook_lines": ["O MACHADO ERA", "EMPRESTADO"], "accent_line": 1,
      "hook_model": "minimal", "label": "PR. FULANO",
      "emphasis": [{"word": "emprestado", "near": 1418.5, "role": "core"}],
      "cover_at": 1.5,                         # segundos DESDE O INÍCIO DO CORTE
      "social_copy": ["parágrafo 1", "parágrafo 2 ... Assista ao episodio completo no Youtube (link na bio)"],
      "edit_style": {"style": "virada", "cues": [{"start": 1.8, "end": 2.8, "text": "Eu ia desistir"}]}}]
                                               # cues em segundos DESDE O INÍCIO DO CORTE
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

from . import descoberta, modelos
from .evidence import apply_adjustments, bounds, query, snap_plan_borders, text_tokens
from .gatekeeper import Gatekeeper
from .jobpaths import work

FPS = 30
VOICES = ("reporter", "narrador", "provocador")
EMPHASIS_ROLES = ("core", "negation", "contrast", "number", "accent")
CTA = "Assista ao episodio completo no Youtube (link na bio)"


def read(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def read_items(path: Path) -> tuple[list[dict[str, Any]], str | None]:
    """Lê a resposta de um curador como veio: aceita cerca ```json, texto antes/depois e o envelope
    {"reviewer_id": ..., "items": [...]}. Devolve (itens, reviewer_id ou None)."""
    raw = Path(path).read_text(encoding="utf-8-sig").strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        fenced = re.search(r"```(?:json)?\s*(.*?)```", raw, re.S)
        body = fenced.group(1) if fenced else raw
        starts = [i for i in (body.find("["), body.find("{")) if i >= 0]
        if not starts:
            raise ValueError(f"{path}: não achei JSON (esperava uma lista [...])")
        data, _ = json.JSONDecoder().raw_decode(body[min(starts):])
    rid = None
    if isinstance(data, dict):
        rid = data.get("reviewer_id")
        data = next((data[k] for k in ("items", "candidatos", "pareceres") if k in data), [data] if data else [])
    if not isinstance(data, list):
        raise ValueError(f"{path}: esperava uma lista de itens")
    return [d for d in data if isinstance(d, dict)], rid


def auto_id(prefix: str) -> str:
    import time

    return f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}"


def load_candidates(files: list[Path]) -> list[dict[str, Any]]:
    """Junta A + autores. Arquivo `autor-<voz>.json` marca os itens como destaque daquela voz.
    Sem reviewer_id, cada arquivo ganha um id próprio (distinto) a partir do nome."""
    out = []
    for f in files:
        items, rid = read_items(f)
        stem = Path(f).stem
        voice = next((v for v in VOICES if stem.endswith(v)), None)
        rid = rid or auto_id(stem)
        for it in items:
            it.setdefault("reviewer_id", rid)
            it["_origem"] = stem
            if voice and not it.get("highlight"):
                it["highlight"] = voice
            out.append(it)
    return out


def write(path: Path, data: Any) -> None:
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z0-9]+", " ", text).split()
    stop = {"a", "o", "e", "de", "do", "da", "dos", "das", "que", "um", "uma", "no", "na", "em", "para", "por", "se"}
    keep = [w for w in words if w not in stop][:4] or words[:3] or ["corte"]
    return "-".join(keep)[:40]


def _source_block(job: Path) -> dict[str, Any]:
    src = read(job / "source.json")
    ins = src.get("inspection") or {}
    v = (ins.get("video_streams") or [{}])[0]
    fps = v.get("fps") or v.get("avg_frame_rate")
    if isinstance(fps, str) and "/" in fps:
        a, b = fps.split("/")
        fps = round(float(a) / float(b), 3) if float(b) else None
    out = {"path": ins.get("source_path") or (src.get("source_identity") or {}).get("path"),
           "duration_seconds": float(ins.get("duration_seconds")),
           "width": v.get("width"), "height": v.get("height"), "fps": fps,
           "sha256": ins.get("sha256") or (src.get("source_identity") or {}).get("sha256")}
    return {k: val for k, val in out.items() if val is not None}


def _quote(transcript: dict, start: float, end: float, limit: int = 220) -> str:
    rows = query(transcript, start, end)
    text = " ".join(str(r.get("text", "")).strip() for r in rows).strip()
    if len(text) <= limit:
        return text or "(sem fala)"
    return text[: limit // 2].rsplit(" ", 1)[0] + " … " + text[-limit // 2:].split(" ", 1)[-1]


def _review(role: str, reviewer: str, cid: str, version: int, status: str, note: str) -> dict[str, Any]:
    return {"role": role, "reviewer_id": reviewer, "candidate_id": cid, "candidate_version": version,
            "status": status, "blind_first_round": True, "critical_blockers": [],
            "notes": [note.strip() or "Sem observações."]}


def _chain(reviews: list[dict[str, Any]], version: int) -> list[dict[str, Any]]:
    """Encadeia A→B→C: quem leu uma versão anterior aponta (continued_by) o papel seguinte e a versão que ele leu."""
    ordered = sorted(reviews, key=lambda r: r["role"])
    for i, r in enumerate(ordered):
        r.pop("continued_by", None)
        if r["candidate_version"] != version and i + 1 < len(ordered):
            nxt = ordered[i + 1]
            r["continued_by"] = {"role": nxt["role"], "candidate_version": nxt["candidate_version"]}
    return ordered


def _history(job: Path, entry: dict[str, Any]) -> None:
    f = work(job, "historico-curadoria.json")
    f.parent.mkdir(parents=True, exist_ok=True)
    data = read(f) if f.is_file() else []
    data.append(entry)
    write(f, data)


SAME_SPAN_SECONDS = 3.0


def _known_spans(job: Path, clips: list[dict[str, Any]]) -> list[tuple[float, float, str | None]]:
    """Bordas (atuais e originais) dos cortes do plano, com a voz se for destaque. O snap move bordas depois do
    init; comparar também com as originais deixa repetir o comando sem duplicar cortes."""
    raw = {c["id"]: c for c in (descoberta.load(job) or {}).get("candidatos", [])}
    out = []
    for c in clips:
        voice = (c.get("highlight") or {}).get("voice")
        if voice and c.get("status") == "withdrawn":
            continue
        out.append((float(c["source_start_seconds"]), float(c["source_end_seconds"]), voice))
        if c["id"] in raw:
            out.append((raw[c["id"]]["start"], raw[c["id"]]["end"], voice))
    return out


def init(job: Path, candidates: list[dict[str, Any]], *, mode: str = "natural", min_s: float = 20,
         max_s: float = 75, preferred: float = 45, snap: bool = True) -> dict[str, Any]:
    plan_path = job / "edit-plan.json"
    transcript = read(job / "transcript.json")
    if plan_path.is_file():
        plan = read(plan_path)
    else:
        plan = {"schema_version": "2.2", "project_id": job.name, "source": _source_block(job),
                "duration_policy": {"mode": mode, "min_seconds": min_s, "max_seconds": max_s,
                                    "preferred_seconds": preferred},
                "clips": []}
    existing = {c["id"] for c in plan["clips"]}
    n = len(plan["clips"])
    created: list[str] = []
    errors: list[str] = []
    repeated: list[str] = []
    accepted: list[dict[str, Any]] = []
    known = _known_spans(job, plan["clips"])
    for i, cand in enumerate(sorted(candidates, key=lambda c: float(c.get("start") or 0))):
        miss = [k for k in ("title", "start", "end", "central_idea", "reviewer_id") if cand.get(k) in (None, "")]
        if miss:
            errors.append(f"candidato {i + 1}: faltam {', '.join(miss)}")
            continue
        start, end = float(cand["start"]), float(cand["end"])
        if not 0 <= start < end <= plan["source"]["duration_seconds"]:
            errors.append(f"{cand['title']}: limites fora da fonte ({start}–{end})")
            continue
        voice = cand.get("highlight")
        if any(v == voice and abs(a - start) <= SAME_SPAN_SECONDS and abs(b - end) <= SAME_SPAN_SECONDS
               for a, b, v in known):
            repeated.append(f"{cand['title']} ({start:.0f}–{end:.0f} s)")
            continue
        known.append((start, end, voice))
        n += 1
        cid = cand.get("id") or f"clip-{n:02d}-{slug(cand['title'])}"
        while cid in existing:
            cid += "-b"
        existing.add(cid)
        quote = _quote(transcript, start, end)
        clip = {
            "id": cid, "version": 1, "title": cand["title"].strip(),
            "source_start_seconds": round(start, 3), "source_end_seconds": round(end, 3),
            "duration_seconds": round(end - start, 3),
            "hook": (cand.get("hook") or quote.split(".")[0]).strip(),
            "central_idea": cand["central_idea"].strip(),
            "development": (cand.get("development") or cand["central_idea"]).strip(),
            "ending": (cand.get("ending") or "").strip() or quote[-80:],
            "editorial_reason": (cand.get("reason") or "Curadoria A sobre map.md.").strip(),
            "evidence": [{"start_seconds": round(start, 3), "end_seconds": round(end, 3), "quote": quote,
                          "source_type": "transcript"}],
            "reviews": [_review("A", cand["reviewer_id"], cid, 1, "passa", cand.get("note") or cand["central_idea"])],
            "curation_status": "in_review", "human_decision": "pending", "render_status": "not_started",
        }
        if cand.get("highlight"):
            if cand["highlight"] not in VOICES:
                errors.append(f"{cid}: highlight deve ser um de {VOICES}")
            else:
                clip["highlight"] = {"voice": cand["highlight"], "creator_id": cand["reviewer_id"]}
        plan["clips"].append(clip)
        created.append(cid)
        accepted.append({"id": cid, "start": round(start, 3), "end": round(end, 3),
                         "origem": cand.get("_origem") or cand["reviewer_id"]})
    if not created:
        return {"ok": not errors, "created": [], "repeated": repeated, "errors": errors}
    warnings = _duplicate_highlights([c for c in plan["clips"] if c["id"] in created], plan["clips"])
    Gatekeeper().validator.validate(plan)
    write(plan_path, plan)
    descoberta.record(job, [], accepted)
    snapped = 0
    if snap and created:
        try:
            snapped = snap_plan_borders(plan_path, clip_ids=created, apply_changes=True)["updated"]
        except Exception as err:  # snap é melhoria; nunca bloqueia
            errors.append(f"snap acústico indisponível: {err}")
    out = {"ok": not errors, "created": created, "snapped": snapped, "errors": errors}
    if repeated:
        out["repeated"] = repeated
    if warnings:
        out["warnings"] = warnings
    return out


def init_files(job: Path, files: list[Path], **kw: Any) -> dict[str, Any]:
    """`init` a partir dos arquivos dos curadores. Arquivo ausente ou ilegível não derruba os outros: fica como
    não recebido e o `next` pede só ele de novo."""
    good, stems, errors = [], [], []
    for f in files:
        try:
            items = load_candidates([f])
        except (ValueError, OSError) as err:
            errors.append(f"{Path(f).name}: {err}")
            continue
        good += items
        stems.append((Path(f).stem, len(items)))
    res = init(job, good, **kw)
    if errors:
        res["ok"], res["errors"] = False, errors + res["errors"]
    if res["created"] or res.get("repeated") or not good:
        descoberta.record(job, [s for s, _ in stems], [])
    resumo = descoberta.summary(job)
    if resumo:
        res["descoberta"] = resumo
    return res


def replace_highlight(job: Path, candidates: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
    """Troca o destaque de uma voz por uma nova escolha do autor: o antigo sai do lote (withdrawn) e o novo entra."""
    voices = {c.get("highlight") for c in candidates}
    if len(candidates) != 1 or not voices <= set(VOICES):
        return {"ok": False, "errors": ["use um arquivo autor-<voz>.json com UM item"]}
    plan_path = job / "edit-plan.json"
    plan = read(plan_path)
    voice = candidates[0]["highlight"]
    old = [c for c in plan["clips"] if (c.get("highlight") or {}).get("voice") == voice and c.get("status") != "withdrawn"]
    for c in old:
        c["status"], c["curation_status"] = "withdrawn", "rejected"
    write(plan_path, plan)
    res = init(job, candidates, **kw)
    res["replaced"] = [c["id"] for c in old]
    return res


def _overlap(a: dict[str, Any], b: dict[str, Any]) -> float:
    s0, e0 = float(a["source_start_seconds"]), float(a["source_end_seconds"])
    s1, e1 = float(b["source_start_seconds"]), float(b["source_end_seconds"])
    inter = max(0.0, min(e0, e1) - max(s0, s1))
    return inter / max(1e-6, min(e0 - s0, e1 - s1))


def _duplicate_highlights(new: list[dict[str, Any]], every: list[dict[str, Any]]) -> list[str]:
    """Destaque que repete (>=80%) o trecho de outro corte quase sempre é rejeitado no B como duplicado."""
    out = []
    for h in new:
        if not h.get("highlight"):
            continue
        for o in every:
            if o["id"] != h["id"] and o.get("status") != "withdrawn" and _overlap(h, o) >= 0.8:
                out.append(f"{h['id']} (autor {h['highlight']['voice']}) repete o trecho de {o['id']}: peça ao autor "
                           f"outro momento (diga a ele para evitar {o['source_start_seconds']:.0f}–"
                           f"{o['source_end_seconds']:.0f} s), salve em autor-{h['highlight']['voice']}.json e rode "
                           f"'curate replace-highlight'.")
                break
    return out


def review(job: Path, role: str, reviewer: str, verdicts: list[dict[str, Any]]) -> dict[str, Any]:
    if role not in ("B", "C"):
        raise ValueError("role deve ser B ou C (A entra pelo init).")
    plan_path = job / "edit-plan.json"
    out: dict[str, Any] = {"passed": [], "revise": [], "rejected": [], "moved": [], "errors": []}
    for v in verdicts:
        plan = read(plan_path)
        clip = next((c for c in plan["clips"] if c["id"] == v.get("id")), None)
        if clip is None:
            out["errors"].append(f"{v.get('id')}: corte não existe")
            continue
        status = v.get("status", "passa")
        if status not in ("passa", "revisar", "rejeitar"):
            out["errors"].append(f"{clip['id']}: status inválido {status}")
            continue
        before = next((r for r in clip.get("reviews", []) if r["role"] == role), None)
        if status == "revisar" and before and before["status"] == "revisar":
            # A 2ª passada só aceita "passa" ou "rejeitar". O corte continua no painel para o usuário restaurar.
            status = "rejeitar"
            v = {**v, "status": status, "note": f"revisar repetido: {v.get('note') or 'sem nota'}"}
        prev = [r for r in clip.get("reviews", []) if r["role"] < role]
        if role == "C" and not any(r["role"] == "B" for r in prev):
            out["errors"].append(f"{clip['id']}: C antes de B")
            continue
        _history(job, {"id": clip["id"], "version": clip["version"], "role": role, "reviewer_id": reviewer, **v})
        if "start" in v or "end" in v:
            req = {"id": clip["id"], "expected_version": clip["version"]}
            for side in ("start", "end"):
                if side in v:
                    req[side] = float(v[side])
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
                json.dump([req], fh)
            res = apply_adjustments(plan_path, job / "transcript.json", fh.name)
            Path(fh.name).unlink(missing_ok=True)
            plan = read(plan_path)
            clip = next(c for c in plan["clips"] if c["id"] == v["id"])
            if res.get("changes"):
                out["moved"].append(clip["id"])
        version = clip["version"]
        clip["reviews"] = _chain(prev + [_review(role, reviewer, clip["id"], version, status, v.get("note", ""))],
                                 version)
        if status == "rejeitar":
            clip["curation_status"] = "rejected"
            clip["status"] = "withdrawn"
            out["rejected"].append(clip["id"])
        elif status == "revisar":
            clip["curation_status"] = "revise"
            out["revise"].append(clip["id"])
        else:
            clip["curation_status"] = "in_review"  # vira "passed" no _finalize, quando C passou e o criativo está completo
            out["passed"].append(clip["id"])
        Gatekeeper().validator.validate(plan)
        write(plan_path, plan)
    out["finalized"] = _finalize(job)
    out["ok"] = not out["errors"]
    return out


def review_files(job: Path, role: str, files: list[Path], reviewer_id: str | None = None) -> dict[str, Any]:
    """Um arquivo por lote. Lote ausente ou ilegível vira erro; os outros entram e o `next` pede só o que faltou."""
    out: dict[str, Any] = {"passed": [], "revise": [], "rejected": [], "moved": [], "errors": []}
    unread = []
    for i, f in enumerate(files, 1):
        try:
            items, rid = read_items(f)
        except (ValueError, OSError) as err:
            unread.append(f"{Path(f).name}: {err}")
            continue
        lot = f"-{i}" if len(files) > 1 else ""
        res = review(job, role, (reviewer_id or rid or auto_id(f"revisor-{role}")) + lot, items)
        for k in ("passed", "revise", "rejected", "moved", "errors"):
            out[k] += res[k]
        out["finalized"] = res["finalized"]
    out["errors"] = unread + out["errors"]
    return {**out, "ok": not out["errors"]}


def creative_files(job: Path, files: list[Path]) -> dict[str, Any]:
    items, unread = [], []
    for f in files:
        try:
            items += read_items(f)[0]
        except (ValueError, OSError) as err:
            unread.append(f"{Path(f).name}: {err}")
    if not items:
        return {"ok": False, "errors": unread or ["nenhum item nas respostas"]}
    res = creative(job, items)
    return {**res, "ok": res["ok"] and not unread, "errors": unread + res["errors"]}


def _finalize(job: Path, exclude: set[str] | None = None) -> list[str]:
    """curation_status=passed só quando A/B/C passaram E o criativo (hook, ênfases, capa, copy, estilo) valida."""
    from .gatekeeper import editorial_digest
    from .next import user_restored, validate
    v = validate(job)
    plan_path = job / "edit-plan.json"
    plan = read(plan_path)
    passed = []
    for c in plan["clips"]:
        if c.get("status") == "withdrawn" or c.get("curation_status") == "rejected":
            continue
        c_ok = any(r["role"] == "C" and r["status"] == "passa" for r in c.get("reviews", []))
        if not c_ok and user_restored(c):
            # Trazido de volta pelo usuário: a decisão editorial dele vale para o conteúdo atual.
            c.setdefault("human_editorial_approval", {
                "version": int(c.get("editorial_version", c.get("version", 1))),
                "editorial_sha256": editorial_digest(plan, c),
                "notes": "Trazido de volta pelo usuário no painel (a curadoria tinha rejeitado).",
            })
            c_ok = True
        if c_ok and c["id"] not in v["errors"] and c["id"] not in (exclude or set()):
            c["curation_status"] = "passed"
            passed.append(c["id"])
        elif c.get("curation_status") == "passed":
            c["curation_status"] = "in_review"
    write(plan_path, plan)
    return passed


def _resolve_word(transcript: dict, clip: dict, word: str, near: float | None) -> dict[str, Any] | None:
    s0, s1 = float(clip["source_start_seconds"]), float(clip["source_end_seconds"])
    want = text_tokens(word)
    best = None
    for seg in transcript.get("segments", []):
        ss, se = bounds(seg)
        if ss is None or se < s0 - 0.1 or ss > s1 + 0.1:
            continue
        for idx, w in enumerate(seg.get("words") or []):
            ws, we = bounds(w)
            if ws is None or ws < s0 - 0.05 or ws > s1:
                continue
            if text_tokens(w.get("word", w.get("text", ""))) != want:
                continue
            dist = abs(ws - near) if near is not None else ws - s0
            if best is None or dist < best[0]:
                best = (dist, {"segmentId": seg["id"], "wordIndex": idx, "word": w.get("word", "").strip(),
                               "sourceStart": round(float(ws), 3)})
    return best[1] if best else None


def creative(job: Path, items: list[dict[str, Any]]) -> dict[str, Any]:
    plan_path = job / "edit-plan.json"
    plan = read(plan_path)
    transcript = read(job / "transcript.json")
    bf = read(job / "briefing.json") if (job / "briefing.json").is_file() else {}
    errors: list[str] = []
    done = []
    image_props: dict[str, list[dict[str, Any]]] = {}
    image_notes: list[str] = []
    from . import tema_central
    items, temas_raw = tema_central.split(items)
    tema_notes = tema_central.save(job, temas_raw) if temas_raw is not None else []
    for it in items:
        clip = next((c for c in plan["clips"] if c["id"] == it.get("id")), None)
        if clip is None:
            errors.append(f"{it.get('id')}: corte não existe")
            continue
        cid = clip["id"]
        dur = float(clip["source_end_seconds"]) - float(clip["source_start_seconds"])
        pres = dict(clip.get("presentation") or {})
        if it.get("title"):
            clip["title"] = it["title"].strip()
        lines = [str(x).strip() for x in (it.get("hook_lines") or []) if str(x).strip()]
        if lines:
            if len(lines) > 3 or sum(len(x.split()) for x in lines) > 9:
                errors.append(f"{cid}: hook_lines aceita até 3 linhas e 9 palavras no total")
            hook = {"model": it.get("hook_model") or bf.get("modelo_hook") or "minimal", "lines": lines[:3]}
            if it.get("accent_line") is not None:
                hook["accentLine"] = min(int(it["accent_line"]), len(lines[:3]) - 1)
            if it.get("label") or bf.get("rotulo"):
                hook["label"] = it.get("label") or bf.get("rotulo")
            pres["openingHook"] = hook
        if it.get("emphasis"):
            ew = []
            for e in it["emphasis"]:
                r = _resolve_word(transcript, clip, e.get("word", ""), e.get("near"))
                if r is None:
                    errors.append(f"{cid}: ênfase '{e.get('word')}' não encontrada dentro do corte")
                    continue
                role = e.get("role", "core")
                ew.append({**r, "role": role if role in EMPHASIS_ROLES else ("core" if role == "core" else "accent")})
            if not 2 <= len(ew) <= 5:
                errors.append(f"{cid}: use de 2 a 5 ênfases válidas (achei {len(ew)})")
            pres["emphasisWords"] = ew
        if it.get("cover_at") is not None:
            pres["coverFrame"] = max(0, min(int(round(float(it["cover_at"]) * FPS)), int(dur * FPS) - 1))
        if it.get("edit_style"):
            st = it["edit_style"]
            cues = [{"startFrame": int(round(float(c["start"]) * FPS)), "endFrame": int(round(float(c["end"]) * FPS)),
                     "text": c["text"]} for c in st.get("cues", [])]
            bad = [c for c in cues if not 0 <= c["startFrame"] < c["endFrame"] <= int(dur * FPS)]
            if bad:
                errors.append(f"{cid}: cue fora do corte (use segundos desde o início do corte, 0–{dur:.1f})")
            pres["editStyle"] = {"style": st["style"], "cues": cues}
        if "images" in it:
            from .auto_media import clean_proposals
            props, perrs = clean_proposals(it["images"])
            image_notes += [f"{cid}: {e}" for e in perrs]
            if isinstance(it["images"], list):
                image_props[cid] = props
        if it.get("social_copy"):
            sc = [p.strip() for p in it["social_copy"]]
            if len(sc) == 2 and not sc[1].endswith(CTA):
                sc[1] = sc[1].rstrip(" .") + ". " + CTA
            clip["social_copy"] = sc
        clip["presentation"] = pres
        done.append(cid)
    try:
        Gatekeeper().validator.validate(plan)
    except Exception as err:
        errors.append(f"schema: {str(err).splitlines()[0]}")
        f = work(job, "curadoria/criativo-erros.json")
        f.parent.mkdir(parents=True, exist_ok=True)
        write(f, {it.get("id", "?"): [errors[-1]] for it in items} | {
            e.partition(": ")[0]: [e.partition(": ")[2]] for e in errors[:-1]})
        return {"ok": False, "errors": errors}
    write(plan_path, plan)
    from .auto_media import save_proposals
    save_proposals(job, image_props)
    by_clip: dict[str, list[str]] = {}
    for e in errors:
        cid, _, msg = e.partition(": ")
        by_clip.setdefault(cid, []).append(msg)
    f = work(job, "curadoria/criativo-erros.json")
    f.parent.mkdir(parents=True, exist_ok=True)
    write(f, by_clip)
    passed = _finalize(job, exclude=set(by_clip))
    from .next import validate
    v = validate(job)
    temas = tema_central.load(job)
    return {"ok": not errors and v["ok"], "updated": done, "passed": passed, "errors": errors,
            "validate": v["errors"], **({"avisos_imagens": image_notes} if image_notes else {}),
            **({"tema_central": temas} if temas else {}), **({"avisos_tema": tema_notes} if tema_notes else {})}


BRIEFING_KEYS = {
    "objetivo": str, "publico": str, "quantidade": (int, dict, type(None)), "duracao": dict,
    "edicao": str, "modelo_hook": str, "rotulo": str,
}


def briefing(job: Path, data: dict[str, Any]) -> dict[str, Any]:
    """Valida e grava <job>/briefing.json (e o preset do canal em dress.json, se informado)."""
    errors = []
    for k, typ in BRIEFING_KEYS.items():
        if k not in data:
            errors.append(f"falta '{k}'")
        elif not isinstance(data[k], typ):
            errors.append(f"'{k}' com tipo errado")
    q = data.get("quantidade")
    n = q.get("min") if isinstance(q, dict) else q
    if (isinstance(q, dict) and set(q) != {"min"}) or (q is not None and (type(n) is not int or n < 1)):
        errors.append("'quantidade' é um mínimo: use null, um inteiro ou {\"min\": N}")
    floor = data.get("piso_por_hora")
    if floor is not None and (isinstance(floor, bool) or not isinstance(floor, (int, float)) or floor <= 0):
        errors.append("'piso_por_hora' deve ser um número maior que zero")
    if data.get("modelos") is not None:
        errors += modelos.errors_in(data["modelos"])
    if data.get("edicao") not in ("natural", "dinamico", "misto"):
        errors.append("'edicao' deve ser natural, dinamico ou misto")
    if data.get("modelo_hook") not in ("minimal", "podcast", "impacto", "editorial"):
        errors.append("'modelo_hook' deve ser minimal, podcast, impacto ou editorial")
    from .auto_media import briefing_errors
    errors += briefing_errors(data)
    d = data.get("duracao") or {}
    if d.get("modo") not in ("natural", "bounded", "preferred"):
        errors.append("'duracao.modo' deve ser natural, bounded ou preferred")
    if errors:
        return {"ok": False, "errors": errors}
    write(job / "briefing.json", data)
    if data.get("preset"):
        from .clip_editor import PRESETS_DIR
        if not (PRESETS_DIR / f"{data['preset']}.yaml").is_file():
            return {"ok": False, "errors": [f"preset '{data['preset']}' não existe em {PRESETS_DIR}"]}
        dress = read(job / "dress.json") if (job / "dress.json").is_file() else {}
        dress["preset"] = data["preset"]
        write(job / "dress.json", dress)
    return {"ok": True, "saved": str(job / "briefing.json")}


def status(job: Path) -> dict[str, Any]:
    plan = read(job / "edit-plan.json")
    rows = []
    for c in plan["clips"]:
        roles = "".join(r["role"] for r in sorted(c.get("reviews", []), key=lambda r: r["role"]))
        pres = c.get("presentation") or {}
        miss = [k for k, ok in (("hook", (pres.get("openingHook") or {}).get("lines")),
                                ("ênfases", pres.get("emphasisWords")), ("capa", pres.get("coverFrame") is not None),
                                ("copy", c.get("social_copy")),
                                ("estilo", pres.get("editStyle") or not c.get("highlight"))) if not ok]
        rows.append({"id": c["id"], "v": c["version"], "pareceres": roles or "-", "curadoria": c["curation_status"],
                     "ativo": c.get("status", "active") != "withdrawn", "falta": miss,
                     "dur": round(float(c["duration_seconds"]), 1), "destaque": (c.get("highlight") or {}).get("voice")})
    resumo = descoberta.summary(job)
    return {**({"descoberta": resumo} if resumo else {}), "clips": rows}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m clipforge.curate", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("init")
    a.add_argument("--job-dir", type=Path, required=True)
    a.add_argument("--candidates", type=Path, action="append", required=True,
                   help="repita para cada arquivo: A-parte1.json, A-parte2.json…, autor-reporter.json…")
    a.add_argument("--mode", choices=("natural", "bounded", "preferred"), help="padrão: o do briefing.json")
    a.add_argument("--min", type=float)
    a.add_argument("--max", type=float)
    a.add_argument("--preferred", type=float)
    a.add_argument("--no-snap", action="store_true")
    b = sub.add_parser("review")
    b.add_argument("--job-dir", type=Path, required=True)
    b.add_argument("--role", required=True, choices=("B", "C"))
    b.add_argument("--reviewer-id", help="id do subagente revisor (padrão: gerado, distinto por papel)")
    b.add_argument("--verdicts", type=Path, action="append", required=True, help="repita para cada lote")
    c = sub.add_parser("creative")
    c.add_argument("--job-dir", type=Path, required=True)
    c.add_argument("--from", dest="src", type=Path, action="append", required=True, help="repita para cada lote")
    r = sub.add_parser("replace-highlight")
    r.add_argument("--job-dir", type=Path, required=True)
    r.add_argument("--candidates", type=Path, required=True, help="autor-<voz>.json com a nova escolha")
    e = sub.add_parser("briefing")
    e.add_argument("--job-dir", type=Path, required=True)
    e.add_argument("--from", dest="src", type=Path, required=True)
    d = sub.add_parser("status")
    d.add_argument("--job-dir", type=Path, required=True)
    args = ap.parse_args(argv)
    if args.cmd == "init":
        bf = args.job_dir / "briefing.json"
        dur = (read(bf).get("duracao") or {}) if bf.is_file() else {}
        res = init_files(args.job_dir, args.candidates, mode=args.mode or dur.get("modo") or "natural",
                         min_s=args.min or dur.get("min") or 20, max_s=args.max or dur.get("max") or 75,
                         preferred=args.preferred or dur.get("alvo") or 45, snap=not args.no_snap)
    elif args.cmd == "replace-highlight":
        res = replace_highlight(args.job_dir, load_candidates([args.candidates]))
    elif args.cmd == "briefing":
        items, _ = read_items(args.src)
        res = briefing(args.job_dir, items[0] if items else {})
    elif args.cmd == "review":
        res = review_files(args.job_dir, args.role, args.verdicts, args.reviewer_id)
    elif args.cmd == "creative":
        res = creative_files(args.job_dir, args.src)
    else:
        res = status(args.job_dir)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
