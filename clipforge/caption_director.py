"""Diretor de legendas dinâmicas e cues empilhados integrado ao emphasisWords do ClipForge."""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Any

EMPH_DEFAULT = {
    "referencia", "tempo", "desculpa", "favorita", "gratis", "gratuito", "limite",
    "irrecusavel", "irresistivel", "ilimitados", "zero", "garantia", "transformar",
    "transforma", "lucro", "colossal", "obrigatoria", "nunca", "hoje", "agora",
    "impossivel", "tudo", "reconhecido", "faturamento", "frustrava", "desconhecido",
    "mil", "ia", "inteligencia", "artificial", "dinheiro", "clientes", "editar",
    "editor", "edicao", "vender", "faturar", "conteudo", "videos", "video",
    "gravar", "postar", "auditavel", "urna", "eleitoral", "nao", "resultado",
}
NEG = {"nao", "nunca", "nada", "nem", "jamais"}
STOP = {
    "mas", "e", "de", "a", "o", "os", "as", "que", "do", "da", "dos", "das", "para",
    "pra", "com", "em", "no", "na", "um", "uma", "se", "por", "ao", "aos", "eu",
    "voce", "vai", "foi", "ser", "ter", "ja", "so", "ate", "como", "isso", "esse",
    "essa", "aqui", "ali", "la", "meu", "minha", "seu", "sua", "te", "me",
}
ENDBREAK = (".", ",", "!", "?", "…", ";", ":")
PAUSE_MS = 400
MAX_WORDS = 4
MIN_SOLO_MS = 340


def _strip_p(t: str) -> str:
    return t.strip(" .,!?;:…\"'-")


def _norm(t: str) -> str:
    t = _strip_p(t).lower()
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def _is_short(t: str) -> bool:
    return len(_strip_p(t)) <= 3


def extract_output_words_from_clip(
    transcript: dict[str, Any],
    edl: dict[str, Any],
    emphasis_words: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Projeta palavras da transcrição original na linha do tempo exata da saída (respeitando jcut_timeline e emphasisWords)."""
    ranges = edl.get("ranges") or []
    jt = edl.get("jcut_timeline") or []
    use_jcut = len(jt) == len(ranges) and len(jt) > 0

    emph_slots = {
        (int(e.get("segmentId", -1)), int(e.get("wordIndex", -1))): e.get("role", "core")
        for e in (emphasis_words or [])
    }

    words_out: list[dict[str, Any]] = []
    out_cursor = 0.0
    for idx, r in enumerate(ranges):
        a = float(r["start"])
        b = float(r["end"])
        if use_jcut:
            jrow = jt[idx]
            # O áudio do take i toca a partir de audio_start_in_output cobrindo audio_duration
            t_base = float(jrow["audio_start_in_output"])
            a_end = min(b, a + float(jrow["audio_duration"]))
        else:
            t_base = out_cursor
            a_end = b
            out_cursor += max(0.0, b - a)

        for seg in transcript.get("segments") or []:
            seg_id = int(seg.get("id", -1))
            seg_words = seg.get("words") or []
            if not seg_words:
                s0 = float(seg.get("source_start", seg.get("start", 0.0)))
                s1 = float(seg.get("source_end", seg.get("end", s0)))
                if s1 <= a or s0 >= a_end:
                    continue
                toks = (seg.get("text") or "").split()
                if not toks:
                    continue
                dur_tok = max(0.08, (min(s1, a_end) - max(s0, a)) / len(toks))
                for wi, tk in enumerate(toks):
                    ws = max(a, s0) + wi * dur_tok
                    we = min(a_end, ws + dur_tok)
                    ts = t_base + (ws - a)
                    te = t_base + (we - a)
                    words_out.append({
                        "text": tk,
                        "startMs": round(ts * 1000),
                        "endMs": round(max(te, ts + 0.12) * 1000),
                        "timestampMs": round(((ts + max(te, ts + 0.12)) / 2) * 1000),
                        "confidence": None,
                        "emphasized": (seg_id, wi) in emph_slots,
                        "emphRole": emph_slots.get((seg_id, wi)),
                    })
                continue

            for wi, w in enumerate(seg_words):
                ws = float(w.get("source_start", w.get("start", 0.0)))
                we = float(w.get("source_end", w.get("end", ws + 0.12)))
                if we <= a + 0.02 or ws >= a_end - 0.02:
                    continue
                txt = (w.get("word") or w.get("text") or "").strip()
                if not txt:
                    continue
                cw_s = max(a, ws)
                cw_e = min(a_end, max(we, cw_s + 0.08))
                ts = max(0.0, t_base + (cw_s - a))
                te = max(ts + 0.12, t_base + (cw_e - a))
                words_out.append({
                    "text": txt,
                    "startMs": round(ts * 1000),
                    "endMs": round(te * 1000),
                    "timestampMs": round(((ts + te) / 2) * 1000),
                    "confidence": w.get("probability"),
                    "emphasized": (seg_id, wi) in emph_slots,
                    "emphRole": emph_slots.get((seg_id, wi)),
                })

    words_out.sort(key=lambda c: c["startMs"])
    # Funde fragmentos de abreviação ("B", ".O" -> "B.O")
    fused: list[dict[str, Any]] = []
    for w in words_out:
        if fused and w["text"].startswith("."):
            fused[-1]["text"] += w["text"]
            fused[-1]["endMs"] = w["endMs"]
        else:
            fused.append(dict(w))
    return fused


def _is_degenerate(w: dict[str, Any]) -> bool:
    if w.get("emphasized"):
        return False
    t = _norm(w["text"])
    if t in EMPH_DEFAULT:
        return False
    return len(_strip_p(w["text"])) <= 2 or (t in STOP and len(_strip_p(w["text"])) <= 3)


def _unsolo(w: dict[str, Any]) -> bool:
    return _is_degenerate(w) or (w["endMs"] - w["startMs"]) < MIN_SOLO_MS


def build_stacked_cues(words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Constrói cues para ShortformStackedCaptions preservando emphasisWords do ClipForge com prioridade."""
    if not words:
        return []
    raw_words = [{"text": w["text"], "fromMs": w["startMs"], "toMs": w["endMs"], "emphasized": bool(w.get("emphasized")), "emphRole": w.get("emphRole")} for w in words]

    cues: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for i, w in enumerate(raw_words):
        cur.append(w)
        nxt = raw_words[i + 1] if i + 1 < len(raw_words) else None
        brk = (
            nxt is None
            or (nxt["fromMs"] - w["toMs"] > PAUSE_MS)
            or w["text"].endswith(ENDBREAK)
            or len(cur) >= MAX_WORDS
        )
        if brk:
            cues.append(cur)
            cur = []

    merged: list[list[dict[str, Any]]] = []
    for cw in cues:
        if (
            len(cw) == 1
            and _unsolo( {"text": cw[0]["text"], "startMs": cw[0]["fromMs"], "endMs": cw[0]["toMs"], "emphasized": cw[0]["emphasized"]} )
            and merged
            and len(merged[-1]) < MAX_WORDS
            and cw[0]["fromMs"] - merged[-1][-1]["toMs"] <= PAUSE_MS
        ):
            merged[-1].append(cw[0])
        else:
            merged.append(cw)

    fixed: list[list[dict[str, Any]]] = []
    i = 0
    while i < len(merged):
        cw = merged[i]
        if (
            len(cw) == 1
            and _unsolo({"text": cw[0]["text"], "startMs": cw[0]["fromMs"], "endMs": cw[0]["toMs"], "emphasized": cw[0]["emphasized"]})
            and i + 1 < len(merged)
            and len(merged[i + 1]) < MAX_WORDS
            and merged[i + 1][0]["fromMs"] - cw[0]["toMs"] <= PAUSE_MS
        ):
            merged[i + 1].insert(0, cw[0])
            i += 1
            continue
        fixed.append(cw)
        i += 1

    for k in range(len(fixed) - 1):
        cw, nxt = fixed[k], fixed[k + 1]
        if len(cw) > 1:
            gap = nxt[0]["fromMs"] - cw[-1]["toMs"]
            remaining_ok = len(cw) > 2 or not _is_degenerate({"text": cw[0]["text"], "emphasized": cw[0]["emphasized"]})
            if gap <= PAUSE_MS and cw[-1]["fromMs"] > nxt[0]["fromMs"] - 260 and remaining_ok:
                nxt.insert(0, cw.pop())

    def _build_lines(ws: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        lines: list[list[dict[str, Any]]] = []
        idx = 0
        while idx < len(ws):
            w = ws[idx]
            first = len(lines) == 0
            lonely = (_is_short(w["text"]) and not first) or (first and len(_strip_p(w["text"])) <= 1)
            if lonely:
                if idx + 1 < len(ws):
                    ln = [w, ws[idx + 1]]
                    idx += 2
                    while idx < len(ws) and _is_short(ws[idx]["text"]) and len(ln) < 3:
                        ln.append(ws[idx])
                        idx += 1
                    lines.append(ln)
                else:
                    lines[-1].append(w)
                    idx += 1
            else:
                lines.append([w])
                idx += 1
        return lines

    def _line_styles(lines: list[list[dict[str, Any]]], offset: int) -> tuple[list[int], list[bool], list[bool]]:
        n = len(lines)
        serif_i = None
        for idx, ln in enumerate(lines):
            if any(w.get("emphasized") or _norm(w["text"]) in EMPH_DEFAULT for w in ln):
                serif_i = idx
                break
        if serif_i is None and n >= 3:
            best = (-1, 0)
            for idx, ln in enumerate(lines):
                for w in ln:
                    t = _norm(w["text"])
                    if t not in STOP and t not in NEG and len(t) > best[1]:
                        best = (idx, len(t))
            if best[0] >= 0:
                serif_i = best[0]
        styles: list[int] = []
        emph = [False] * n
        alt = [0, 3, 1]
        ai = offset % 3
        for idx, ln in enumerate(lines):
            if idx == serif_i:
                styles.append(2)
                emph[idx] = any(w.get("emphasized") or _norm(w["text"]) in EMPH_DEFAULT for w in ln)
                continue
            txts = [_norm(w["text"]) for w in ln]
            if any(t in NEG for t in txts):
                styles.append(0 if idx % 2 == 0 else 3)
            elif all(t in STOP for t in txts) and not (idx == 0 and len(ln) == 1):
                styles.append(1)
            else:
                styles.append(alt[ai % 3])
                ai += 1
        boost = [False] * n
        if len(lines[0]) == 1 and len(_strip_p(lines[0][0]["text"])) <= 3:
            boost[0] = True
            if styles[0] in (1, 2):
                styles[0] = 0
        return styles, boost, emph

    out: list[dict[str, Any]] = []
    solo_alt = 0
    for ci, cw in enumerate(fixed):
        start = cw[0]["fromMs"]
        end = cw[-1]["toMs"]
        if len(cw) == 1:
            is_hi = bool(cw[0].get("emphasized")) or _norm(cw[0]["text"]) in EMPH_DEFAULT
            preset = "SOLO_OUTLINE" if is_hi else ("SOLO_BIG" if solo_alt % 2 == 0 else "SOLO_OUTLINE")
            solo_alt += 1
            lines = [[cw[0]]]
            styles, boost, emph = [0], [False], [False]
        else:
            preset = "STACK_MIXED"
            lines = _build_lines(cw)
            styles, boost, emph = _line_styles(lines, ci)
        nxt_start = fixed[ci + 1][0]["fromMs"] if ci + 1 < len(fixed) else None
        gap_after = (nxt_start - end) if nxt_start is not None else 9999
        exit_ = "blur_up" if gap_after > PAUSE_MS else "abrupt"
        out.append({
            "i": ci, "startMs": start, "endMs": end, "preset": preset, "exit": exit_,
            "styleOffset": ci % 4, "lineStyles": styles, "lineBoost": boost, "lineEmph": emph,
            "lines": [[{"text": x["text"], "fromMs": x["fromMs"], "toMs": x["toMs"]} for x in ln] for ln in lines],
        })

    for k in range(len(out)):
        lastto = max(w["toMs"] for ln in out[k]["lines"] for w in ln)
        if k + 1 < len(out):
            nxt = out[k + 1]["startMs"]
            gap = nxt - lastto
            out[k]["endMs"] = nxt if gap <= 700 else min(lastto + 400, nxt)
        else:
            out[k]["endMs"] = lastto + 500
    return out


def export_shortform_caption_data(
    transcript: dict[str, Any],
    edl: dict[str, Any],
    out_dir: Path,
    *,
    emphasis_words: list[dict[str, Any]] | None = None,
) -> tuple[Path, Path]:
    """Escreve captions.json (@remotion/captions) e caption-cues.json (stacked)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    words = extract_output_words_from_clip(transcript, edl, emphasis_words=emphasis_words)
    caps_path = out_dir / "captions.json"
    cues_path = out_dir / "caption-cues.json"
    caps_payload = [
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
    cues_payload = build_stacked_cues(words)
    caps_path.write_text(json.dumps(caps_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    cues_path.write_text(json.dumps(cues_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return caps_path, cues_path
