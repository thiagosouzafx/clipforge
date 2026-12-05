"""Detecção de pausas pela energia do áudio (fonte da verdade para ONDE há silêncio).

O silencedetect com limiar fixo em dB não enxerga as pausas de um culto (reverberação, ruído de
sala): o "silêncio" fica acima do limiar e quase nada é cortado. Aqui o limiar é relativo ao próprio
corte: entre o ruído de fundo (p10) e a voz (p95) do trecho, em janelas de 10 ms.

As palavras da transcrição só protegem o miolo (os timestamps do ASR esticam a palavra por cima da
pausa); a borda de cada corte é definida pela energia, com uma folga curta antes do ataque e depois
do decaimento, para a emenda não ficar robótica.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import numpy as np

HOP = 0.01            # janela de energia (s)
SR = 16000
THRESHOLD_FRAC = 0.30  # limiar = p10 + 30% da distância até a voz (p95)
MIN_DYNAMIC_DB = 10.0  # abaixo disso não há fala/pausa distinguível (música, ruído): não corta
PAD_BEFORE = 0.05     # mantido antes do ataque da próxima fala
PAD_AFTER = 0.07      # mantido depois do decaimento da fala anterior
MIN_CUT = 0.06        # pedaço de corte menor que isso não vale a emenda
MIN_JOIN = 0.12       # depois de proteger as palavras, emendas que tiram menos que isso são desfeitas
BRIDGE = 0.05         # picos curtos (estalo, respiração) dentro da pausa não a dividem
CORE_FRAC = 0.30      # miolo da palavra = [início + 30%, fim − 30%]
CORE_MAX = 0.50       # duração considerada da palavra (o fim do ASR costuma esticar sobre a pausa)


def pause_params(preset: dict[str, Any] | None) -> dict[str, float]:
    """Folgas e limiar configuráveis no preset (silences.pad_before_ms, pad_after_ms, threshold)."""
    sil = (preset or {}).get("silences") or {}
    return {
        "pad_before": float(sil.get("pad_before_ms", PAD_BEFORE * 1000)) / 1000.0,
        "pad_after": float(sil.get("pad_after_ms", PAD_AFTER * 1000)) / 1000.0,
        "frac": float(sil.get("threshold", THRESHOLD_FRAC)),
    }


def word_core(ws: float, we: float) -> tuple[float, float]:
    """Miolo protegido de uma palavra: nunca se corta dentro dele."""
    d = max(0.0, min(we - ws, CORE_MAX))
    return ws + CORE_FRAC * d, ws + (1.0 - CORE_FRAC) * d


def envelope_db(src: Path | str, start: float, end: float) -> np.ndarray:
    """Energia RMS (dB) em janelas de 10 ms do áudio da fonte em [start, end], suavizada em 50 ms."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{max(0.0, end - start):.3f}", "-i", str(src),
         "-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
        capture_output=True, timeout=120,
    ).stdout
    x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    return envelope_from_samples(x)


def envelope_from_samples(x: np.ndarray, sr: int = SR) -> np.ndarray:
    hop = int(sr * HOP)
    n = len(x) // hop
    if n <= 0:
        return np.zeros(0, dtype=np.float32)
    fr = x[: n * hop].reshape(n, hop)
    db = 20.0 * np.log10(np.sqrt((fr.astype(np.float64) ** 2).mean(axis=1)) + 1e-6)
    k = 5
    return np.convolve(db, np.ones(k) / k, mode="same") if n >= k else db


def low_runs(db: np.ndarray, frac: float = THRESHOLD_FRAC) -> list[tuple[int, int]]:
    """Trechos (em janelas) abaixo do limiar adaptativo, com pontes sobre picos curtos."""
    if db.size < 10:
        return []
    p10, p95 = np.percentile(db, [10, 95])
    if p95 - p10 < MIN_DYNAMIC_DB:
        return []
    low = db < p10 + frac * (p95 - p10)
    runs: list[list[int]] = []
    i, n = 0, len(low)
    while i < n:
        if not low[i]:
            i += 1
            continue
        j = i
        while j < n and low[j]:
            j += 1
        if runs and (i - runs[-1][1]) * HOP <= BRIDGE:
            runs[-1][1] = j
        else:
            runs.append([i, j])
        i = j
    return [(a, b) for a, b in runs]


def _subtract(spans: list[tuple[float, float]], a: float, b: float) -> list[tuple[float, float]]:
    out = []
    for s, e in spans:
        if b <= s or a >= e:
            out.append((s, e))
            continue
        if a > s:
            out.append((s, a))
        if b < e:
            out.append((b, e))
    return out


def plan_cuts(
    db: np.ndarray,
    start: float,
    end: float,
    *,
    min_pause: float,
    words: list[tuple[float, float]] | None = None,
    pad_before: float = PAD_BEFORE,
    pad_after: float = PAD_AFTER,
    frac: float = THRESHOLD_FRAC,
) -> list[tuple[float, float]]:
    """Trechos (tempo de fonte) a remover: pausas >= min_pause, menos as folgas e os miolos das palavras.

    Pausas no começo e no fim do corte também saem (o corte começa na fala e termina no decaimento).
    """
    n = len(db)
    cuts: list[tuple[float, float]] = []
    for a, b in low_runs(db, frac):
        t0, t1 = start + a * HOP, min(end, start + b * HOP)
        lead, tail = a == 0, b >= n
        if not (lead or tail) and t1 - t0 < min_pause:
            continue
        ca = start if lead else t0 + pad_after
        cb = end if tail else t1 - pad_before
        if lead and tail:
            continue  # tudo "silêncio": nada a fazer
        if cb - ca > 0:
            cuts.append((ca, cb))
    for ws, we in words or []:
        ca, cb = word_core(ws, we)
        if cb - ca <= 0:
            continue
        cuts = _subtract(cuts, ca - pad_before, cb + pad_after)
    return [(round(a, 3), round(b, 3)) for a, b in cuts if b - a >= MIN_CUT]


MIN_KEEP = 0.6        # trecho mantido mínimo entre duas remoções (padrão do preset)


def filter_tiny(
    spans: list[tuple[float, float]],
    words: list[tuple[float, float]] | None,
    *,
    min_removal: float,
    min_keep: float,
) -> tuple[list[tuple[float, float]], int]:
    """Filtro por duração, DEPOIS das folgas e da proteção das palavras.

    spans = trechos mantidos (ordenados). Devolve (novos trechos, quantas remoções foram ignoradas).
    1. Remoção (lacuna interna) menor que min_removal é desfeita: só criaria um jumpcut.
    2. Trecho mantido interno menor que min_keep entre duas remoções: se não tem miolo de palavra, sai e as
       duas remoções viram uma; se tem palavra, desfaz a remoção vizinha menor (nunca corta palavra).
    """
    cores = [word_core(a, b) for a, b in (words or [])]
    has_word = lambda a, b: any(cb > a and ca < b for ca, cb in cores)
    out = [list(s) for s in spans]
    ignored = 0
    # 1) remoções curtas
    i = 1
    while i < len(out):
        if out[i][0] - out[i - 1][1] < min_removal:
            out[i - 1][1] = out[i][1]
            del out[i]
            ignored += 1
        else:
            i += 1
    # 2) ilhas curtas entre remoções
    changed = True
    while changed and min_keep > 0:
        changed = False
        for i in range(1, len(out) - 1):
            a, b = out[i]
            if b - a >= min_keep:
                continue
            if not has_word(a, b):
                del out[i]  # as remoções vizinhas viram uma só
            else:
                gl = a - out[i - 1][1]
                gr = out[i + 1][0] - b
                if gl <= gr:
                    out[i - 1][1] = b
                    del out[i]
                else:
                    out[i][1] = out[i + 1][1]
                    del out[i + 1]
                ignored += 1
            changed = True
            break
    return [(round(a, 3), round(b, 3)) for a, b in out], ignored
