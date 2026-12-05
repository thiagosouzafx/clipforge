"""Pré-triagem determinística: transforma transcript.json em um mapa compacto.

O mapa (map.md) é o único material que os agentes de curadoria leem por inteiro.
Ele divide a gravação em blocos de assunto, omite música/silêncio e anota sinais
editoriais heurísticos. Os agentes puxam texto literal só dos blocos que escolherem
via `clipforge.evidence window`. Nenhuma decisão editorial é tomada aqui.

Uso:
    python -m clipforge.triage --job-dir jobs/<job> [--json]
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

from clipforge.runtime import read_json, write_json

STOPWORDS = set(
    """a à ao aos as às até com como da das de dela dele deles do dos e é ela ele eles em entre era essa esse
    esta este eu foi há isso isto já lá lhe mais mas me mesmo meu minha muito na nas nem no nos nós num numa
    o os ou para pela pelas pelo pelos por porque pra quando que quem se sem ser seu sua são só também te tem
    tá tô um uma umas uns você vocês vai vou ter tinha estava está estão então assim aqui aí ali gente coisa
    coisas né tipo bem bom sim não ia isso nessa nesse naquele aquela aquele daí onde porquê pois sobre cada
    fazer faz fez dizer diz disse falar fala falou ver vê vamos pode pouco agora hoje ainda sempre nunca todo toda
    todos todas tudo nada outro outra outros outras ela dela deles meu meus minhas teu tua seus suas nosso nossa
    estamos somos ser sendo sido seja tão quanto qual quais lo la los las num nessa neste nesta desse dessa
    deste desta daquele daquela algum alguma alguns algumas tava tá ah eh hum uh ó oh olha ok""".split()
)

SIGNALS = {
    "pergunta": re.compile(r"\?"),
    "contraste": re.compile(r"\b(mas|porém|só que|entretanto|no entanto|na verdade|ao contrário|apesar)\b"),
    "história": re.compile(r"\b(eu lembro|um dia|certa vez|naquele dia|aconteceu|quando eu era|minha mãe|meu pai|meu filho|minha filha|eu estava|eu tava)\b"),
    "ênfase": re.compile(r"\b(nunca|jamais|ninguém|todo mundo|impossível|incrível|imagina|absurdo|o segredo|a verdade é)\b"),
    "dado": re.compile(r"(\d+([.,]\d+)?|\b(mil|milhões|bilhões|por cento|metade|dobro)\b)"),
    "conclusão": re.compile(r"\b(por isso|é por isso|então a|a lição|o ponto é|resumindo|no fim)\b"),
}
WEIGHTS = {"pergunta": 1.0, "contraste": 1.2, "história": 1.6, "ênfase": 1.0, "dado": 0.6, "conclusão": 1.2}

TOKEN = re.compile(r"[a-zà-ú]+", re.IGNORECASE)


def tokens(text: str) -> list[str]:
    return [t for t in (w.lower() for w in TOKEN.findall(text)) if len(t) > 2 and t not in STOPWORDS]


def cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    return dot / (math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values())))


def fmt(t: float) -> str:
    t = int(round(t))
    h, m, s = t // 3600, (t % 3600) // 60, t % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def clip_text(text: str, n: int, tail: bool = False) -> str:
    text = " ".join(text.split())
    if len(text) <= n:
        return text
    if tail:
        cut = text[-n:]
        return "…" + cut[cut.find(" ") + 1 :]
    cut = text[:n]
    return cut[: cut.rfind(" ")] + "…"


def load_segments(transcript: dict) -> list[dict]:
    segs = []
    for s in transcript.get("segments", []):
        text = (s.get("text") or "").strip()
        if not text:
            continue
        segs.append({
            "id": s.get("id"),
            "start": float(s.get("source_start", s["start"])),
            "end": float(s.get("source_end", s["end"])),
            "text": text,
            "logprob": s.get("avg_logprob"),
        })
    return segs


def mark_music(segs: list[dict], window: float = 45.0) -> list[bool]:
    """Marca segmentos de canto/louvor ou transcrição ruim: alta repetição de linhas, baixa confiança."""
    flags = [False] * len(segs)
    i = 0
    while i < len(segs):
        j = i
        while j < len(segs) and segs[j]["end"] - segs[i]["start"] < window:
            j += 1
        chunk = segs[i:j] or [segs[i]]
        lines = [" ".join(tokens(s["text"])) for s in chunk]
        lines = [l for l in lines if l]
        rep = 1 - len(set(lines)) / len(lines) if lines else 0
        grams = Counter()
        for l in lines:
            w = l.split()
            grams.update(zip(w, w[1:], w[2:]))
        gram_rep = sum(c for c in grams.values() if c >= 3) / max(1, sum(grams.values()))
        probs = [s["logprob"] for s in chunk if s["logprob"] is not None]
        lowconf = probs and sum(probs) / len(probs) < -0.9
        if rep >= 0.35 or gram_rep >= 0.45 or lowconf:
            for k in range(i, max(j, i + 1)):
                flags[k] = True
        i = max(j, i + 1)
    return flags


def segment_blocks(segs: list[dict], min_s: float, max_s: float, ctx: float = 60.0) -> list[tuple[int, int]]:
    """Divide em blocos de assunto: escolhe a fronteira com menor coesão lexical e maior pausa."""
    n = len(segs)
    toks = [Counter(tokens(s["text"])) for s in segs]
    score = [0.0] * n  # score[j] = custo de cortar antes do segmento j
    for j in range(1, n):
        left, right = Counter(), Counter()
        k = j - 1
        while k >= 0 and segs[j]["start"] - segs[k]["start"] <= ctx:
            left.update(toks[k]); k -= 1
        k = j
        while k < n and segs[k]["end"] - segs[j]["start"] <= ctx:
            right.update(toks[k]); k += 1
        gap = max(0.0, segs[j]["start"] - segs[j - 1]["end"])
        score[j] = cosine(left, right) - 0.12 * min(gap, 4.0)
    blocks, s = [], 0
    while s < n:
        best, best_j = None, None
        j = s + 1
        while j < n and segs[j - 1]["end"] - segs[s]["start"] <= max_s:
            if segs[j - 1]["end"] - segs[s]["start"] >= min_s and (best is None or score[j] < best):
                best, best_j = score[j], j
            j += 1
        if best_j is None:
            if j >= n:
                blocks.append((s, n)); break
            best_j = j  # um único segmento muito longo
        blocks.append((s, best_j))
        s = best_j
    # funde um último bloco curto ao anterior
    if len(blocks) > 1 and segs[blocks[-1][1] - 1]["end"] - segs[blocks[-1][0]]["start"] < min_s / 2:
        a, _ = blocks[-2]; blocks[-2:] = [(a, n)]
    return blocks


def build(transcript: dict, min_s: float = 40.0, max_s: float = 150.0) -> dict:
    segs = load_segments(transcript)
    if not segs:
        raise ValueError("transcript.json sem segmentos com texto.")
    music = mark_music(segs)
    doc_df = Counter()
    blocks_raw = segment_blocks(segs, min_s, max_s)
    block_toks = []
    for a, b in blocks_raw:
        t = Counter()
        for s in segs[a:b]:
            t.update(tokens(s["text"]))
        block_toks.append(t)
        doc_df.update(set(t))
    nblocks = len(blocks_raw)
    blocks, skipped = [], []
    for idx, ((a, b), btoks) in enumerate(zip(blocks_raw, block_toks)):
        chunk = segs[a:b]
        start, end = chunk[0]["start"], chunk[-1]["end"]
        dur = end - start
        text = " ".join(s["text"] for s in chunk)
        music_ratio = sum(music[a:b]) / (b - a)
        words = len(text.split())
        wps = words / dur if dur else 0
        if music_ratio >= 0.6 or wps < 0.8:
            skipped.append({"start": round(start, 2), "end": round(end, 2), "reason": "música/repetição" if music_ratio >= 0.6 else "pouca fala"})
            continue
        low = text.lower()
        sig = {k: len(rx.findall(low)) for k, rx in SIGNALS.items()}
        raw = sum(WEIGHTS[k] * min(v, 4) for k, v in sig.items()) / max(1.0, dur / 60)
        pace = 1.0 if 1.8 <= wps <= 3.8 else 0.7
        kw = sorted(btoks, key=lambda w: btoks[w] * math.log((1 + nblocks) / (1 + doc_df[w])), reverse=True)[:6]
        blocks.append({
            "id": f"B{len(blocks) + 1:02d}",
            "start": round(start, 2), "end": round(end, 2), "duration": round(dur, 1),
            "segments": [chunk[0]["id"], chunk[-1]["id"]],
            "keywords": kw, "signals": {k: v for k, v in sig.items() if v},
            "score": round(raw * pace, 3),
            "first": clip_text(chunk[0]["text"], 90),
            "last": clip_text(chunk[-1]["text"], 70, tail=True),
        })
    ranked = sorted(b["score"] for b in blocks)
    for b in blocks:
        pct = ranked.index(b["score"]) / max(1, len(ranked) - 1)
        b["stars"] = 3 if pct >= 0.75 else 2 if pct >= 0.4 else 1
    return {
        "duration": round(segs[-1]["end"], 2),
        "blocks": blocks,
        "skipped": skipped,
        "params": {"min_s": min_s, "max_s": max_s},
    }


def render_map(job_id: str, data: dict, transcript: str = "<job>/transcript.json") -> str:
    from clipforge.jobpaths import launcher

    abbrev = {"pergunta": "?", "contraste": "ctr", "história": "hist", "ênfase": "enf", "dado": "dado", "conclusão": "concl"}
    out = [
        f"# Mapa {job_id} · {fmt(data['duration'])} · {len(data['blocks'])} blocos",
        "Estrelas e sinais são heurísticos (não decidem nada). Leia trechos com:",
        f"`{launcher()} evidence window --transcript {transcript} --start S --end E`",
        "",
    ]
    for b in data["blocks"]:
        sig = " ".join(f"{abbrev[k]}{v}" for k, v in b["signals"].items())
        out.append(
            f"{b['id']} {fmt(b['start'])}-{fmt(b['end'])} ({int(b['duration'])}s) {'★' * b['stars']}{'·' * (3 - b['stars'])} "
            f"[{', '.join(b['keywords'])}] {sig}\n  «{b['first']}» … «{b['last']}»"
        )
    if data["skipped"]:
        spans = ", ".join(f"{fmt(s['start'])}-{fmt(s['end'])} {s['reason']}" for s in data["skipped"])
        out += ["", f"Omitidos: {spans}"]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--job-dir", required=True, type=Path)
    p.add_argument("--min-seconds", type=float, default=40.0)
    p.add_argument("--max-seconds", type=float, default=150.0)
    p.add_argument("--json", action="store_true", help="Imprime resumo em JSON.")
    args = p.parse_args(argv)
    job = args.job_dir
    data = build(read_json(job / "transcript.json"), args.min_seconds, args.max_seconds)
    write_json(job / "triage.json", data)
    text = render_map(job.name, data, (job / "transcript.json").as_posix())
    (job / "map.md").write_text(text, encoding="utf-8")
    summary = {"map": (job / "map.md").as_posix(), "blocks": len(data["blocks"]), "skipped": len(data["skipped"]),
               "map_chars": len(text), "approx_tokens": len(text) // 3}
    print(json.dumps(summary, ensure_ascii=False) if args.json else f"map.md: {summary['blocks']} blocos, ~{summary['approx_tokens']} tokens")
    return 0


if __name__ == "__main__":
    sys.exit(main())
