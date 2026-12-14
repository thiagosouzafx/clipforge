"""Descoberta por partes: divide a fonte, mede o que cada curador A leu e decide se falta uma rodada extra.

O volume de cortes não pode depender de o modelo "estar num bom dia". Por isso o `next`:
1. divide os blocos do map.md em partes de ~20 min, com um curador A (e um piso de cortes) por parte;
2. registra cada `evidence window --tag A-parteN` em curadoria/leituras.jsonl;
3. depois do `curate init`, pede UMA rodada extra só para a parte que ficou abaixo do piso ou pouco lida;
4. só então chama os autores de destaque, já sabendo quais trechos foram escolhidos.

Estado: curadoria/descoberta.json. Sem esse arquivo (jobs de versões anteriores), nada aqui interfere.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any

from .jobpaths import work
from .runtime import read_json, write_json

PART_MAX_SECONDS = 25 * 60  # na prática, partes de 15 a 25 min: 90 min = 4 partes
FLOOR_PER_HOUR = 20
MIN_COVERAGE = 0.60
GAP_SECONDS = 20.0  # trecho não lido menor que isto não conta
VOICES = ("reporter", "narrador", "provocador")
_MAP_LINE = re.compile(r"^(B\d+) ([\d:]+)-([\d:]+) \(", re.M)

Span = tuple[float, float]


def folder(job: Path) -> Path:
    return work(job, "curadoria")


def clock(t: float) -> str:
    t = int(round(t))
    h, m, s = t // 3600, (t % 3600) // 60, t % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


# ---------------------------------------------------------------- piso pedido pelo usuário

def requested_min(briefing: dict[str, Any]) -> int | None:
    """`quantidade` do briefing: null, inteiro ou {"min": N}. O número é sempre um mínimo, nunca um alvo."""
    q = briefing.get("quantidade")
    if isinstance(q, dict):
        q = q.get("min")
    return int(q) if q else None


def part_min(speech: float, total: float, briefing: dict[str, Any]) -> int:
    asked = requested_min(briefing)
    if asked:
        value = asked * speech / total if total else asked
    else:
        value = float(briefing.get("piso_por_hora") or FLOOR_PER_HOUR) * speech / 3600
    return max(1, math.ceil(round(value, 6)))


# ---------------------------------------------------------------- partes

def _seconds(text: str) -> float:
    out = 0
    for piece in text.split(":"):
        out = out * 60 + int(piece)
    return float(out)


def load_blocks(job: Path) -> list[dict[str, Any]]:
    """Blocos com fala: triage.json, senão as linhas do map.md, senão a transcrição em fatias de ~2 min."""
    f = job / "triage.json"
    if f.is_file():
        rows = read_json(f).get("blocks") or []
        if rows:
            return [{"id": b["id"], "start": float(b["start"]), "end": float(b["end"])} for b in rows]
    f = job / "map.md"
    rows = _MAP_LINE.findall(f.read_text(encoding="utf-8")) if f.is_file() else []
    if rows:
        return [{"id": i, "start": _seconds(a), "end": _seconds(b)} for i, a, b in rows]
    out: list[dict[str, Any]] = []
    for s in read_json(job / "transcript.json").get("segments", []):
        a, b = float(s.get("source_start", s["start"])), float(s.get("source_end", s["end"]))
        if out and b - out[-1]["start"] <= 120:
            out[-1]["end"] = b
        else:
            out.append({"id": f"B{len(out) + 1:02d}", "start": a, "end": b})
    return out


def split(blocks: list[dict[str, Any]], briefing: dict[str, Any]) -> list[dict[str, Any]]:
    """Partes equilibradas de ~20 min de FALA (música e silêncio não contam), cortando só entre blocos."""
    if not blocks:
        return []
    durations = [b["end"] - b["start"] for b in blocks]
    total = sum(durations)
    n = min(len(blocks), max(1, math.ceil(total / PART_MAX_SECONDS)))
    edges, acc, sums = [0], 0.0, []
    for d in durations:
        acc += d
        sums.append(acc)
    for k in range(1, n):
        target = total * k / n
        options = range(edges[-1] + 1, len(blocks) - (n - k) + 1)
        edges.append(min(options, key=lambda i: abs(sums[i - 1] - target)))
    edges.append(len(blocks))
    parts = []
    for k in range(n):
        chunk = blocks[edges[k]:edges[k + 1]]
        speech = sum(b["end"] - b["start"] for b in chunk)
        parts.append({"n": k + 1, "inicio": round(chunk[0]["start"], 2), "fim": round(chunk[-1]["end"], 2),
                      "fala": round(speech, 1), "min": part_min(speech, total, briefing),
                      "blocos": [[b["start"], b["end"]] for b in chunk]})
    return parts


def tag(part: dict[str, Any], extra: bool = False) -> str:
    return f"A-parte{part['n']}" + ("-extra" if extra else "")


# ---------------------------------------------------------------- estado

def _state_file(job: Path) -> Path:
    return folder(job) / "descoberta.json"


def load(job: Path) -> dict[str, Any] | None:
    f = _state_file(job)
    return read_json(f) if f.is_file() else None


def ensure(job: Path, briefing: dict[str, Any]) -> dict[str, Any]:
    """Cria o estado. Enquanto nenhuma resposta chegou, refaz as partes (o briefing pode ter mudado)."""
    state = load(job)
    if state and state["recebidos"]:
        return state
    state = {"partes": split(load_blocks(job), briefing), "recebidos": [], "candidatos": []}
    write_json(_state_file(job), state)
    return state


def record(job: Path, received: list[str], candidates: list[dict[str, Any]]) -> None:
    """Guarda quais respostas chegaram e as bordas originais de cada candidato aceito."""
    state = load(job)
    if state is None:
        return
    state["recebidos"] += [r for r in received if r not in state["recebidos"]]
    state["candidatos"] += candidates
    write_json(_state_file(job), state)
    write_json(folder(job) / "resumo.json", summary(job, state))


# ---------------------------------------------------------------- leituras

def log_read(transcript: Path, name: str, start: float, end: float) -> None:
    """Anexa uma leitura. Vários curadores gravam ao mesmo tempo; falha de gravação nunca atrapalha a leitura."""
    f = folder(Path(transcript).resolve().parent) / "leituras.jsonl"
    lock = f.with_suffix(".lock")
    row = (json.dumps({"tag": name, "start": start, "end": end}) + "\n").encode("utf-8")
    held = False
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(100):
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
                held = True
                break
            except OSError:
                try:
                    if time.time() - lock.stat().st_mtime > 10:  # sobra de um processo morto
                        lock.unlink(missing_ok=True)
                except OSError:
                    pass
                time.sleep(0.02)
        with f.open("ab") as out:
            out.write(row)
    except OSError:
        pass
    finally:
        if held:
            try:
                lock.unlink(missing_ok=True)
            except OSError:
                pass


def reads(job: Path) -> dict[str, list[Span]]:
    f = folder(job) / "leituras.jsonl"
    out: dict[str, list[Span]] = {}
    for line in f.read_text(encoding="utf-8").splitlines() if f.is_file() else []:
        try:
            row = json.loads(line)
            out.setdefault(row["tag"], []).append((float(row["start"]), float(row["end"])))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def union(spans: list[Span]) -> list[Span]:
    out: list[Span] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def _unread_blocks(part: dict[str, Any], spans: list[Span]) -> list[Span]:
    out = []
    for a, b in part["blocos"]:
        for x, y in union(spans):
            if y <= a or x >= b:
                continue
            if x > a:
                out.append((a, x))
            a = max(a, y)
        if a < b:
            out.append((a, b))
    return out


def coverage(part: dict[str, Any], spans: list[Span]) -> float:
    missing = sum(b - a for a, b in _unread_blocks(part, spans))
    return max(0.0, 1 - missing / part["fala"]) if part["fala"] else 1.0


def unread(part: dict[str, Any], spans: list[Span]) -> list[Span]:
    """Trechos de fala não lidos, juntando vizinhos separados por menos de 5 s."""
    out: list[Span] = []
    for a, b in _unread_blocks(part, spans):
        if out and a - out[-1][1] < 5:
            out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return [(a, b) for a, b in out if b - a >= GAP_SECONDS]


# ---------------------------------------------------------------- checagem

def _count(state: dict[str, Any], part: dict[str, Any], *, with_extra: bool) -> int:
    names = {tag(part)} | ({tag(part, True)} if with_extra else set())
    last = part["n"] == len(state["partes"])
    nxt = math.inf if last else state["partes"][part["n"]]["inicio"]
    first = 0 if part["n"] == 1 else part["inicio"]
    return sum(c["origem"] in names or (c["origem"] == "A" and first <= c["start"] < nxt)
               for c in state["candidatos"])


def check(job: Path, state: dict[str, Any], part: dict[str, Any], *, with_extra: bool = False) -> dict[str, Any]:
    logs = reads(job)
    spans = logs.get(tag(part), []) + (logs.get(tag(part, True), []) if with_extra else [])
    # Nenhuma leitura registrada em parte alguma = o ambiente não deixou gravar: não dá para cobrar cobertura.
    cov = coverage(part, spans) if logs else None
    n = _count(state, part, with_extra=with_extra)
    return {"cobertura": cov, "candidatos": n, "faltam": max(0, part["min"] - n), "spans": spans,
            "ok": n >= part["min"] and (cov is None or cov >= MIN_COVERAGE)}


def step(job: Path, state: dict[str, Any] | None = None) -> tuple[str, list[Any]] | None:
    """O que ainda falta na descoberta: ("A", partes), ("A extra", partes), ("autores", vozes) ou None."""
    state = state or load(job)
    if state is None:
        return None
    got = set(state["recebidos"])
    if "A" not in got:  # "A" = resposta única, no formato antigo
        missing = [p for p in state["partes"] if tag(p) not in got]
        if missing:
            return "A", missing
    weak = [p for p in state["partes"] if tag(p, True) not in got and not check(job, state, p)["ok"]]
    if weak:
        return "A extra", weak
    voices = [v for v in VOICES if f"autor-{v}" not in got]
    return ("autores", voices) if voices and state["candidatos"] else None


def summary(job: Path, state: dict[str, Any] | None = None) -> dict[str, Any] | None:
    state = state or load(job)
    if state is None:
        return None
    current = step(job, state)
    closed = current is None or current[0] == "autores"
    rows, warnings = [], []
    for p in state["partes"]:
        c = check(job, state, p, with_extra=True)
        cov = None if c["cobertura"] is None else round(100 * c["cobertura"])
        rows.append({"parte": p["n"], "trecho": f"{clock(p['inicio'])}-{clock(p['fim'])}",
                     "minutos_fala": round(p["fala"] / 60, 1), "lido_pct": cov, "candidatos": c["candidatos"],
                     "minimo": p["min"], "por_hora": round(c["candidatos"] / (p["fala"] / 3600), 1) if p["fala"] else 0,
                     "rodada_extra": tag(p, True) in state["recebidos"]})
        if closed and not c["ok"]:
            read = "leitura não registrada" if cov is None else f"{cov}% lida"
            warnings.append(f"Parte {p['n']} ({rows[-1]['trecho']}): {c['candidatos']} cortes para um mínimo de "
                            f"{p['min']}, {read}, mesmo depois da rodada extra.")
    speech = sum(p["fala"] for p in state["partes"])
    total = sum(r["candidatos"] for r in rows)
    return {"partes": rows, "candidatos": total, "por_hora": round(total / (speech / 3600), 1) if speech else 0,
            "avisos": warnings}


def warnings(job: Path) -> list[str]:
    data = summary(job)
    return data["avisos"] if data else []
