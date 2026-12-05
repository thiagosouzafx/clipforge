"""Emendas J-cut / L-cut por deslocamento do corte de IMAGEM (o áudio fica onde a remoção de pausas deixou).

J-cut: a fala do próximo trecho começa enquanto a imagem do anterior ainda está na tela (a imagem troca
`ms` depois do áudio). L-cut: a imagem troca `ms` antes e o áudio do trecho anterior termina sobre ela.
A duração total não muda, então legendas, cues e a prévia ao vivo continuam alinhados com o render.
"""

from __future__ import annotations

from typing import Any

FPS = 30
MAX_MS = 400.0
SHARE = 0.25  # nunca desloca mais que 25% do trecho mais curto da emenda


def joins_of(pres: dict[str, Any] | None, preset: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = (pres or {}).get("joins") or (preset or {}).get("joins") or {}
    mode = cfg.get("mode", "none")
    ms = max(0.0, min(MAX_MS, float(cfg.get("ms", 0) or 0)))
    return {"mode": mode if mode in ("none", "j", "l") else "none", "ms": ms}


def video_ranges(ranges: list[dict[str, Any]], joins: dict[str, Any] | None) -> list[tuple[float, float]]:
    """Faixas de fonte da IMAGEM de cada trecho, com a mesma duração total das faixas de áudio."""
    spans = [(float(r["start"]), float(r["end"])) for r in ranges]
    cfg = joins or {}
    mode = cfg.get("mode", "none")
    if mode not in ("j", "l") or len(spans) < 2:
        return spans
    want = round(min(MAX_MS, float(cfg.get("ms", 0) or 0)) / 1000.0 * FPS)
    if want <= 0:
        return spans
    sign = 1 if mode == "j" else -1
    out = [list(s) for s in spans]
    for k in range(1, len(spans)):
        lim = int(SHARE * min(spans[k - 1][1] - spans[k - 1][0], spans[k][1] - spans[k][0]) * FPS)
        d = sign * min(want, max(0, lim)) / FPS
        out[k - 1][1] += d
        out[k][0] += d
    return [(round(a, 6), round(b, 6)) for a, b in out]
