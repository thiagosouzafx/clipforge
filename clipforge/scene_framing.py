"""Enquadramento por planos (presentation.scenes) contra a duração do corte editado.

`scenes` são planos em quadros de SAÍDA (30 fps): {startFrame, endFrame, cameraX}. Num corte vestido a saída é a soma
dos `sourceIntervals` (trechos removidos por dentro não contam), não o intervalo bruto source_start..source_end.

Este módulo é a única régua dessa conta: a montagem do Root, as props do render e da prévia e o `next --validate` usam
as mesmas funções, para que o que o usuário vê no painel seja o que sai no render. Planos que não cobrem o corte
(ex.: o corte foi encurtado depois) não derrubam o render: são ignorados e o corte volta ao enquadramento automático.
"""
from __future__ import annotations

import sys
from typing import Any

FPS = 30


def _intervals(clip: dict[str, Any]) -> list[tuple[float, float]]:
    pres = clip.get("presentation") or {}
    out = []
    for iv in pres.get("sourceIntervals") or []:
        a = float(iv.get("sourceStart", iv.get("source_start", 0.0)))
        b = float(iv.get("sourceEnd", iv.get("source_end", 0.0)))
        if b > a:
            out.append((a, b))
    return out


def output_frames(clip: dict[str, Any]) -> int:
    """Quadros do corte como sai no render: soma dos sourceIntervals; sem eles, o intervalo bruto."""
    ivs = _intervals(clip)
    if ivs:
        total = sum(b - a for a, b in ivs)
    else:
        total = float(clip["source_end_seconds"]) - float(clip["source_start_seconds"])
    return max(1, round(total * FPS))


def scenes_problem(clip: dict[str, Any]) -> str | None:
    """None se os planos (se houver) cobrem o corte em ordem; senão, o motivo em português."""
    scenes = (clip.get("presentation") or {}).get("scenes") or []
    if not scenes:
        return None
    end = 0
    try:
        for s in scenes:
            if int(s["startFrame"]) != end or int(s["endFrame"]) <= end:
                return "os planos (scenes) têm lacuna ou estão fora de ordem"
            end = int(s["endFrame"])
    except (KeyError, TypeError, ValueError):
        return "os planos (scenes) estão malformados"
    want = output_frames(clip)
    if abs(end - want) > 1:  # 1 quadro de folga para arredondamento
        return f"os planos (scenes) cobrem {end} quadros, mas o corte editado tem {want}"
    return None


def framing_props(clip: dict[str, Any], *, warn: bool = True) -> dict[str, Any]:
    """staticCameraX/scenes válidos + containSource, para as props da prévia e do render.

    Planos inválidos são deixados de fora (o corte usa o enquadramento automático) e geram um aviso no stderr."""
    pres = clip.get("presentation") or {}
    out: dict[str, Any] = {}
    if "staticCameraX" in pres:
        out["staticCameraX"] = pres["staticCameraX"]
    if pres.get("scenes"):
        problem = scenes_problem(clip)
        if problem is None:
            out["scenes"] = pres["scenes"]
        elif warn:
            print(f"[{clip.get('id', '?')}] {problem}: ignorados, o corte usa o enquadramento automático "
                  "(para limpar: clip-editor --refazer-enquadramento).", file=sys.stderr)
    out["containSource"] = not ({"staticCameraX", "scenes"} & out.keys())
    return out


def _look(scene: dict[str, Any]) -> dict[str, Any]:
    """O que o plano mostra (cameraX e o que mais vier), sem os quadros."""
    return {k: v for k, v in scene.items() if k not in ("startFrame", "endFrame")}


def remap_scenes(scenes: list[dict[str, Any]], old_intervals: list[dict[str, Any]],
                 new_intervals: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """Leva os planos de uma edição para outra pelo tempo da fonte (bordas mexidas, trechos tirados ou devolvidos).

    Cada quadro novo pega o enquadramento do plano que mostrava aquele instante da fonte; material que não estava na edição
    antiga pega o plano mais próximo. Devolve None se não der para remapear."""
    def spans(ivs: list[dict[str, Any]]) -> list[tuple[float, float]]:
        return [(float(i.get("sourceStart", i.get("start", 0.0))), float(i.get("sourceEnd", i.get("end", 0.0))))
                for i in ivs]

    old, new = spans(old_intervals or []), spans(new_intervals or [])
    if not scenes or not old or not new:
        return None
    old_total = max(1, round(sum(b - a for a, b in old) * FPS))
    if abs(int(scenes[-1]["endFrame"]) - old_total) > 1:
        return None  # os planos já não batiam com a edição antiga

    def cam_at(frame: int) -> Any:
        frame = min(max(0, frame), int(scenes[-1]["endFrame"]) - 1)
        for s in scenes:
            if int(s["startFrame"]) <= frame < int(s["endFrame"]):
                return _look(s)
        return _look(scenes[-1])

    def old_frame(t: float) -> int:
        cursor, best, best_d = 0.0, 0, float("inf")
        for a, b in old:
            if a <= t < b:
                return int((cursor + t - a) * FPS)
            d = a - t if t < a else t - b
            if d < best_d:
                best_d, best = d, int((cursor + (0.0 if t < a else b - a - 1e-6)) * FPS)
            cursor += b - a
        return best

    new_total = max(1, round(sum(b - a for a, b in new) * FPS))
    out: list[dict[str, Any]] = []
    cursor = 0.0
    frame_starts = []
    for a, b in new:
        frame_starts.append((cursor, a, b))
        cursor += b - a
    for f in range(new_total):
        t_out = (f + 0.5) / FPS
        for c0, a, b in frame_starts:
            if t_out < c0 + (b - a) or (c0, a, b) == frame_starts[-1]:
                cam = cam_at(old_frame(a + min(t_out - c0, b - a - 1e-6)))
                break
        if out and _look(out[-1]) == cam:
            out[-1]["endFrame"] = f + 1
        else:
            out.append({"startFrame": f, "endFrame": f + 1, **cam})
    return out
