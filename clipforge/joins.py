"""Emendas J-cut / L-cut por deslocamento do corte de IMAGEM (o áudio fica onde a remoção de pausas deixou).

J-cut: a fala do próximo trecho começa enquanto a imagem do anterior ainda está na tela (a imagem troca
`ms` depois do áudio). L-cut: a imagem troca `ms` antes e o áudio do trecho anterior termina sobre ela.
A duração total não muda, então legendas, cues e a prévia ao vivo continuam alinhados com o render.

Extensão segura: no J-cut a imagem do trecho anterior continua dentro do que foi cortado (logo depois do fim dele);
no L-cut a imagem do próximo entra antes, também no trecho cortado. Se ali havia fala (palavras removidas), a boca
mexeria sem som. Por isso cada emenda só estende até onde o trecho cortado está sem fala (`room`, calculado pelas
palavras da transcrição em clip_editor.save_clip e guardado em presentation.joins.room) e nunca deixa um bloco visível
com menos de MIN_VISIBLE. Emenda sem nada cortado no meio (divisão manual, S) é imagem contínua: sempre em sincronia.
Prévia, render, transições e enquadramento usam a mesma função (video_ranges).
"""

from __future__ import annotations

from typing import Any

FPS = 30
MAX_MS = 2000.0
MIN_VISIBLE = 0.3  # s: nenhum bloco fica com menos imagem que isto por causa de um J/L
SPEECH_MARGIN = 0.06  # s de folga antes/depois da fala no trecho cortado
LEGACY_SHARE = 0.25  # plano sem `room` (antigo ou sem transcrição): a regra antiga, 25% do trecho mais curto
LEGACY_MAX_MS = 400.0
_EPS = 2e-3


def joins_of(pres: dict[str, Any] | None, preset: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = (pres or {}).get("joins") or (preset or {}).get("joins") or {}
    mode = cfg.get("mode", "none")
    ms = max(0.0, min(MAX_MS, float(cfg.get("ms", 0) or 0)))
    out: dict[str, Any] = {"mode": mode if mode in ("none", "j", "l") else "none", "ms": ms}
    if isinstance(cfg.get("room"), list):
        out["room"] = cfg["room"]
    return out


def setting(joins: dict[str, Any] | None) -> dict[str, Any]:
    """Só o que o usuário escolhe (sem o room calculado): é o que vai para o padrão do projeto e para "usar em todos"."""
    j = joins or {}
    return {k: j[k] for k in ("mode", "ms") if k in j}


def _core(ws: float, we: float) -> tuple[float, float]:
    from .pauses import word_core

    return word_core(ws, we)


def speech_room(ranges: list[dict[str, Any]], words: list[tuple[float, float]]) -> list[dict[str, Any]]:
    """Por emenda: quanto do trecho cortado está sem fala, do lado do J (depois do fim do anterior) e do L (antes do
    início do próximo). t/n = fim do anterior / início do próximo (fonte). j/l = None quando não há nada cortado."""
    cores = sorted(_core(float(a), float(b)) for a, b in words)
    out = []
    for r0, r1 in zip(ranges, ranges[1:]):
        a1, b0 = float(r0["end"]), float(r1["start"])
        gap = b0 - a1
        item: dict[str, Any] = {"t": round(a1, 3), "n": round(b0, 3)}
        if gap < _EPS:
            item.update(j=None, l=None)
        else:
            inside = [(cs, ce) for cs, ce in cores if ce > a1 and cs < b0]
            first = min((max(cs, a1) for cs, _ in inside), default=b0)
            last = max((min(ce, b0) for _, ce in inside), default=a1)
            margin_j = SPEECH_MARGIN if inside else 0.0
            item["j"] = round(max(0.0, min(gap, first - a1 - margin_j)), 3)
            item["l"] = round(max(0.0, min(gap, b0 - last - margin_j)), 3)
        out.append(item)
    return out


def _room_for(room: list[dict[str, Any]] | None, a1: float, b0: float, mode: str) -> tuple[float | None, bool]:
    """(espaço sem fala em s ou None se ilimitado, achou?)"""
    for it in room or []:
        if abs(float(it.get("t", -1)) - a1) < _EPS and abs(float(it.get("n", -1)) - b0) < _EPS:
            v = it.get(mode)
            return (None if v is None else float(v)), True
    return None, False


def plan(ranges: list[dict[str, Any]], joins: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Por emenda: pedido x aplicado (ms) e o motivo do limite ("fala" | "curto" | "bloco" | "antigo" | None).

    curto = o trecho cortado ali (uma pausa, por exemplo) é menor que o pedido."""
    spans = [(float(r["start"]), float(r["end"])) for r in ranges]
    cfg = joins or {}
    mode = cfg.get("mode", "none")
    if mode not in ("j", "l") or len(spans) < 2:
        return []
    want_f = round(min(MAX_MS, max(0.0, float(cfg.get("ms", 0) or 0))) / 1000.0 * FPS)
    out = []
    cur = 0.0
    for k in range(1, len(spans)):
        (a0, a1), (b0, b1) = spans[k - 1], spans[k]
        cur += a1 - a0
        contiguous = b0 - a1 < _EPS
        side = (b1 - b0) if mode == "j" else (a1 - a0)  # bloco que perde imagem
        caps: list[tuple[int, str]] = [(int(max(0.0, side - MIN_VISIBLE) * FPS + 1e-6), "bloco")]
        if not contiguous:
            room, found = _room_for(cfg.get("room"), a1, b0, mode)
            if found and room is not None:
                # Espaço = o trecho cortado inteiro: o limite é o tamanho dele (passar disso repetiria a imagem do
                # outro bloco fora de sincronia), não a fala.
                caps.append((int(room * FPS + 1e-6), "curto" if room >= (b0 - a1) - _EPS else "fala"))
            elif not found:
                legacy = min(LEGACY_SHARE * min(a1 - a0, b1 - b0), LEGACY_MAX_MS / 1000.0)
                caps.append((int(legacy * FPS + 1e-6), "antigo"))
        d, why = want_f, None
        for c, reason in caps:
            if c < d:
                d, why = max(0, c), reason
        out.append({"at": round(cur, 3), "source": round(b0, 3), "contiguous": contiguous,
                    "want_ms": round(want_f * 1000 / FPS), "ms": round(d * 1000 / FPS), "frames": d, "why": why})
    return out


def video_ranges(ranges: list[dict[str, Any]], joins: dict[str, Any] | None) -> list[tuple[float, float]]:
    """Faixas de fonte da IMAGEM de cada trecho, com a mesma duração total das faixas de áudio."""
    spans = [(float(r["start"]), float(r["end"])) for r in ranges]
    items = plan(ranges, joins)
    if not items:
        return spans
    sign = 1 if (joins or {}).get("mode") == "j" else -1
    out = [list(s) for s in spans]
    for k, it in enumerate(items, start=1):
        d = sign * it["frames"] / FPS
        out[k - 1][1] += d
        out[k][0] += d
    return [(round(a, 6), round(b, 6)) for a, b in out]


def summary(ranges: list[dict[str, Any]], joins: dict[str, Any] | None) -> dict[str, Any]:
    """Para o painel: o que foi aplicado em cada emenda e quantas ficaram com o tempo inteiro."""
    items = plan(ranges, joins)
    cfg = joins or {}
    return {"mode": cfg.get("mode", "none"), "ms": round(float(cfg.get("ms", 0) or 0)),
            "total": len(items), "full": sum(1 for it in items if it["why"] is None), "items": items}
