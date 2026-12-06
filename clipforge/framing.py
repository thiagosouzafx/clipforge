"""Enquadramento automático 9:16: rosto em cada plano, troca de câmera e quem fala no plano aberto.

Roda no proxy do corte (sem modelo novo: o mesmo YOLOv5n de pessoas do tracking).

1. Trocas de câmera: diferença entre quadros consecutivos (todos os quadros), no quadro exato.
2. Pessoas por plano: detecção a cada 1 s e logo após cada troca; a cabeça é refinada com uma segunda detecção só na metade de cima
   da pessoa (o corpo inteiro puxa o centro para o lado dos braços).
3. Plano com uma pessoa: a câmera fica parada no rosto (mediana do plano) e só acompanha se ela andar.
4. Plano aberto (2+ pessoas do mesmo porte): segue quem fala, pelo movimento do rosto (boca, cabeça) enquanto há
   fala, com histerese para não ficar pulando. A troca é um corte seco, como num switcher.

Saída: pontos em tempo de PROXY {t, cx, cy} (cx/cy normalizados 0–1). Uma troca seca vira dois pontos colados.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import av
import numpy as np

from .tracking import detect_persons_in_frame

ENGINE = 2
MODEL = Path(__file__).resolve().parent.parent / "models" / "tracking" / "yolov5n.onnx"
SAMPLE_SEC = 1.0
CUT_MIN = 12.0          # diferença média (0–255, 64×36 cinza) que já é troca de câmera
CUT_RATIO = 8.0         # … e tantas vezes a mediana do corte
MIN_SHOT_SEC = 0.4
STEP = 0.001            # distância entre os dois pontos de um corte seco
SPEAKER_WIN = 1.0       # janela de análise de quem fala (s)
SPEAKER_SWITCH = 1.35   # o outro precisa mexer tanto assim a mais para trocar
SPEAKER_HOLD = 2.0      # tempo mínimo num falante antes de trocar


@dataclass
class Person:
    bx: list[float] = field(default_factory=list)     # centro do corpo em cada amostra
    off: list[float] = field(default_factory=list)    # cabeça − corpo, nas amostras refinadas
    cys: list[float] = field(default_factory=list)
    head: list[float] | None = None                   # caixa da cabeça+ombros [x1, y1, x2, y2] normalizada
    height: float = 0.0

    @property
    def n(self) -> int:
        return len(self.bx)

    @property
    def offset(self) -> float:
        return float(np.median(self.off)) if self.off else 0.0

    @property
    def cx(self) -> float:
        return float(np.median(self.bx)) + self.offset

    @property
    def cy(self) -> float:
        return float(np.median(self.cys)) if self.cys else 0.35


def _head(rgb: np.ndarray, box: list[float]) -> list[float] | None:
    """Cabeça+ombros: detecção de pessoa na metade de cima da caixa do corpo."""
    H, W = rgb.shape[:2]
    x1, y1, x2, y2 = box
    crop = np.ascontiguousarray(rgb[int(y1):int(min(H, y1 + 0.5 * (y2 - y1))), int(x1):int(x2)])
    if crop.shape[0] < 16 or crop.shape[1] < 16:
        return None
    found = detect_persons_in_frame(crop, conf_threshold=0.25, model_path=MODEL)
    if not found:
        return None
    b = max(found, key=lambda z: z["score"] * z["height"])["box"]
    return [(x1 + b[0]) / W, (y1 + b[1]) / H, (x1 + b[2]) / W, (y1 + b[3]) / H]


def _people(rgb: np.ndarray, refine: bool) -> list[dict[str, Any]]:
    """Pessoas no quadro. refine: também acha a cabeça (custa uma detecção a mais por pessoa)."""
    H, W = rgb.shape[:2]
    out = []
    for q in detect_persons_in_frame(rgb, conf_threshold=0.3, model_path=MODEL):
        if q["height"] < 0.3 * H:
            continue  # gente pequena no fundo, reflexo, quadro na parede
        x1, y1, x2, y2 = q["box"]
        d = {"bx": q["center_x"] / W, "height": q["height"] / H, "top": y1 / H, "head": None}
        if refine:
            d["head"] = _head(rgb, q["box"])
        out.append(d)
    return out


def _cluster(samples: list[list[dict[str, Any]]]) -> list[Person]:
    """Agrupa as detecções do plano por posição: cada grupo é uma pessoa fixa no plano."""
    people: list[Person] = []
    for dets in samples:
        for d in dets:
            hit = next((p for p in people if abs(float(np.median(p.bx)) - d["bx"]) < 0.09), None)
            if hit is None:
                hit = Person()
                people.append(hit)
            hit.bx.append(d["bx"])
            hit.height = max(hit.height, d["height"])
            if d["head"]:
                h = d["head"]
                hit.off.append((h[0] + h[2]) / 2 - d["bx"])
                hit.cys.append(h[1] + 0.3 * (h[3] - h[1]))
                hit.head = h
            else:
                hit.cys.append(d["top"] + 0.1 * d["height"])
    need = max(1, round(0.35 * len(samples)))
    people = [p for p in people if p.n >= need]
    if people:
        big = max(p.height for p in people)
        people = [p for p in people if p.height >= 0.6 * big]  # só quem tem porte de protagonista no plano
    for p in people:
        if p.head is None:  # sem refino: cabeça estimada no terço central do alto do corpo
            x, w = p.cx, 0.12 * p.height
            p.head = [x - w, p.cy - 0.1, x + w, p.cy + 0.2]
    return sorted(people, key=lambda p: p.cx)


def _scan(video: Path, t0: float, t1: float) -> tuple[list[float], list[tuple[float, list[dict[str, Any]]]], float]:
    """Uma passada: trocas de câmera (todos os quadros) e pessoas a cada SAMPLE_SEC e logo após cada troca."""
    cuts: list[float] = []
    samples: list[tuple[float, list[dict[str, Any]]]] = []
    recent: list[float] = []
    with av.open(str(video)) as c:
        s = c.streams.video[0]
        s.thread_type = "AUTO"
        tb = float(s.time_base)
        fps = float(s.average_rate or 30)
        if t0 > 0.5:
            c.seek(int((t0 - 0.5) / tb), stream=s)
        prev = None
        next_sample = t0
        refined = 0  # amostras com cabeça refinada no plano atual
        for f in c.decode(s):
            if f.pts is None:
                continue
            t = float(f.pts * tb)
            if t < t0 - 1 / fps:
                continue
            if t > t1:
                break
            g = f.reformat(width=64, height=36, format="gray").to_ndarray().astype(np.float32)
            if prev is not None:
                d = float(np.abs(g - prev).mean())
                med = float(np.median(recent)) if recent else d
                if (t > t0 and d >= CUT_MIN and d >= CUT_RATIO * max(0.1, med)
                        and (not cuts or t - cuts[-1] >= MIN_SHOT_SEC)):
                    cuts.append(round(t, 3))
                    next_sample, refined = t, 0
                recent = (recent + [d])[-90:]
            prev = g
            if t >= next_sample:
                refine = refined < 3
                samples.append((t, _people(f.to_ndarray(format="rgb24"), refine)))
                refined += refine
                next_sample = t + SAMPLE_SEC
    return cuts, samples, fps


def _mouth_energy(video: Path, a: float, b: float, people: list[Person]) -> tuple[np.ndarray, np.ndarray]:
    """Movimento no rosto de cada pessoa, quadro a quadro, no trecho [a, b] (plano aberto)."""
    ts, rows = [], []
    with av.open(str(video)) as c:
        s = c.streams.video[0]
        s.thread_type = "AUTO"
        tb = float(s.time_base)
        c.seek(int(max(0.0, a - 0.5) / tb), stream=s)
        prev = None
        boxes = None
        for f in c.decode(s):
            if f.pts is None:
                continue
            t = float(f.pts * tb)
            if t < a:
                continue
            if t > b:
                break
            g = f.reformat(format="gray").to_ndarray().astype(np.float32)
            H, W = g.shape
            if boxes is None:
                boxes = []
                for p in people:
                    x1, y1, x2, y2 = p.head
                    w, h = x2 - x1, y2 - y1
                    # Rosto: faixa central da cabeça, do alto da cabeça até o queixo (metade de cima da caixa).
                    boxes.append((int((x1 + 0.25 * w) * W), int(y1 * H), int((x2 - 0.25 * w) * W), int((y1 + 0.55 * h) * H)))
            if prev is not None:
                rows.append([float(np.abs(g[y1:y2, x1:x2] - prev[y1:y2, x1:x2]).mean()) if x2 > x1 and y2 > y1 else 0.0
                             for x1, y1, x2, y2 in boxes])
                ts.append(t)
            prev = g
    return np.array(ts), np.array(rows)


def _speech_mask(ts: np.ndarray, speech: list[tuple[float, float]]) -> np.ndarray:
    m = np.zeros(len(ts), dtype=bool)
    for a, b in speech:
        m |= (ts >= a) & (ts <= b)
    return m


def _active_speaker(video: Path, a: float, b: float, people: list[Person],
                    speech: list[tuple[float, float]]) -> list[tuple[float, int]]:
    """[(t, índice da pessoa)] — trocas de falante dentro do plano aberto."""
    ts, e = _mouth_energy(video, a, b, people)
    if not len(ts):
        return [(a, 0)]
    talking = _speech_mask(ts, speech)
    wins = []
    t = a
    while t < b:
        m = (ts >= t) & (ts < t + SPEAKER_WIN)
        mm = m & talking
        if mm.sum() >= 5:
            wins.append((t, e[mm].mean(axis=0)))
        elif m.any():
            wins.append((t, None))  # silêncio: mantém quem estava
        t += SPEAKER_WIN / 2
    talk = [(t, v) for t, v in wins if v is not None]
    if not talk:
        return [(a, int(np.argmax([p.height for p in people])))]
    # Quem começa: quem mais mexe o rosto com fala no plano inteiro (o início sozinho engana: quem escuta também
    # se mexe, e a frase de quem falava antes do corte ainda está terminando).
    cur = int(np.argmax(np.median([v for _, v in talk], axis=0)))
    out = [(a, cur)]
    since, streak = a, 0
    for t, v in talk:
        best = int(np.argmax(v))
        if best != cur and v[best] >= SPEAKER_SWITCH * max(1e-3, v[cur]):
            streak += 1
            # Troca só com 2 janelas seguidas a favor do outro e depois de um tempo mínimo no falante atual.
            if streak >= 2 and t - since >= SPEAKER_HOLD:
                start = t - SPEAKER_WIN / 2  # a vantagem começou na janela anterior
                cur, since, streak = best, start, 0
                out.append((max(a, start), cur))
        else:
            streak = 0
    return out


def analyze(video: Path | str, t0: float, t1: float, speech: list[tuple[float, float]] | None = None) -> dict[str, Any]:
    """Plano de enquadramento do trecho [t0, t1] do vídeo (tempo do arquivo)."""
    video = Path(video)
    cuts, samples, _fps = _scan(video, t0, t1)
    bounds = [t0, *[c for c in cuts if t0 < c < t1], t1]
    shots = []
    last_cx, last_cy = 0.5, 0.4
    for a, b in zip(bounds, bounds[1:]):
        dets = [d for t, d in samples if a <= t < b]
        people = _cluster(dets) if dets else []
        if not people:
            shots.append({"start": a, "end": b, "kind": "vazio", "points": [(a, last_cx, last_cy, True)]})
            continue
        if len(people) == 1:
            p = people[0]
            pts = [(a, p.cx, p.cy, True)]
            if max(p.bx) - min(p.bx) > 0.12:  # a pessoa anda: acompanha suave (mediana móvel de 3 amostras)
                track = [(t, next((d["bx"] + p.offset for d in ds if abs(d["bx"] + p.offset - p.cx) < 0.25), None))
                         for t, ds in samples if a <= t < b]
                track = [(t, x) for t, x in track if x is not None]
                for i in range(len(track)):
                    xs = [x for _, x in track[max(0, i - 1):i + 2]]
                    pts.append((track[i][0], float(np.median(xs)), p.cy, False))
            shots.append({"start": a, "end": b, "kind": "fechado", "points": pts})
            last_cx, last_cy = pts[-1][1], p.cy
            continue
        turns = _active_speaker(video, a, b, people, speech or [])
        pts = [(t, people[i].cx, people[i].cy, True) for t, i in turns]
        shots.append({"start": a, "end": b, "kind": "aberto", "people": [round(p.cx, 3) for p in people],
                      "speakers": [[round(t, 3), i] for t, i in turns], "points": pts})
        last_cx, last_cy = pts[-1][1], pts[-1][2]
    points: list[dict[str, float]] = []
    for shot in shots:
        for t, cx, cy, cut in shot["points"]:
            if points and cut:  # troca seca: repete o enquadramento anterior até um instante antes
                points.append({"t": round(t - STEP, 3), "cx": points[-1]["cx"], "cy": points[-1]["cy"]})
            points.append({"t": round(t, 3), "cx": round(float(cx), 4), "cy": round(float(cy), 4)})
        shot["points"] = [[round(t, 3), round(float(x), 4)] for t, x, _, _ in shot["points"]]
    points.append({"t": round(t1, 3), "cx": points[-1]["cx"], "cy": points[-1]["cy"]})
    return {"engine": ENGINE, "cuts": cuts, "shots": shots, "points": points}


def track_at(points: list[dict[str, Any]], ts: float, key: str = "cx") -> float:
    """Valor do enquadramento num instante (interpolação linear; as trocas secas são pontos colados)."""
    if not points:
        return 0.5 if key == "cx" else 0.4
    if ts <= points[0]["ts"]:
        return float(points[0][key])
    for p, q in zip(points, points[1:]):
        if p["ts"] <= ts <= q["ts"]:
            u = (ts - p["ts"]) / max(1e-6, q["ts"] - p["ts"])
            return float(p[key] + (q[key] - p[key]) * u)
    return float(points[-1][key])
