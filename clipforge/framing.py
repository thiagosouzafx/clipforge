"""Enquadramento automático 9:16: rosto em cada plano, troca de câmera e quem fala no plano aberto.

Roda no proxy do corte (sem modelo novo: o mesmo YOLOv5n de pessoas do tracking).

1. Trocas de câmera: diferença entre quadros consecutivos (todos os quadros), no quadro exato.
2. Pessoas por plano: detecção a cada 0,5 s e logo após cada troca; a cabeça é refinada com uma segunda detecção só
   na metade de cima da pessoa. Figurantes (pequenos, no escuro ou desfocados perto dos outros) não contam.
3. Plano com uma pessoa: a câmera fica parada no rosto e só acompanha se ela andar; o rosto vai para o terço oposto
   ao lado para onde ela olha (o lado com mais espaço livre na frente dela).
4. Plano aberto parado com duas pessoas (podcast, mesa): segue quem fala, pelo movimento na região da boca enquanto
   há fala. Só conta o que fica no corte editado, e a troca só acontece depois de 1,2 s seguidos de vantagem do
   outro. Corte seco.
5. Plano com três ou mais pessoas, gente andando ou câmera na mão (culto, palco, entrevista no meio do povo): segue a
   pessoa principal (maior, iluminada, nítida, perto do centro) e não larga dela por um figurante.

Saída: pontos em tempo de PROXY {t, cx, cy} (cx/cy normalizados 0–1). Uma troca seca vira dois pontos colados.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import av
import numpy as np

from .tracking import detect_persons_in_frame

ENGINE = 3
MODEL = Path(__file__).resolve().parent.parent / "models" / "tracking" / "yolov5n.onnx"
CUT_MIN = 12.0          # diferença média (0–255, 64×36 cinza) que já é troca de câmera
CUT_RATIO = 8.0         # … e tantas vezes a mediana do corte
MIN_SHOT_SEC = 0.4
STEP = 0.001            # distância entre os dois pontos de um corte seco
SPEAKER_WIN = 1.0       # janela de análise de quem fala (s)
SPEAKER_SWITCH = 1.35   # o outro precisa ter tanto assim a mais para trocar
SPEAKER_HOLD = 2.0      # (motor antigo) tempo mínimo num falante antes de trocar
SWITCH_SEC = 1.2        # vantagem contínua do outro antes da troca
CROP_W = (9 / 16) / (16 / 9)
THIRD = CROP_W / 6      # rosto no terço: deslocamento do centro do recorte

# Etapas do motor novo, na ordem em que entraram (a bateria mede uma a uma; todas ligadas em produção).
STEPS = ("boca", "voz", "editado", "segura", "figurantes", "anda", "olhar")
# "voz" (boca acompanhando a energia do áudio) não melhorou a bateria com o áudio misturado do podcast: fica desligada.
DEFAULT = ("boca", "editado", "segura", "figurantes", "anda", "olhar")
ACTIVE = set(os.environ.get("CLIPFORGE_FRAMING_STEPS", ",".join(DEFAULT)).split(",")) - {""}


def on(step: str) -> bool:
    return step in ACTIVE


def sample_sec() -> float:
    return 0.5 if on("anda") else 1.0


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
    gray = rgb.mean(axis=2, dtype=np.float32)
    out = []
    for q in detect_persons_in_frame(rgb, conf_threshold=0.3, model_path=MODEL):
        if q["height"] < 0.3 * H:
            continue  # gente pequena no fundo, reflexo, quadro na parede
        x1, y1, x2, y2 = q["box"]
        top = gray[max(0, int(y1)):max(0, int(y1)) + max(2, int(0.25 * (y2 - y1))), max(0, int(x1)):max(1, int(x2))]
        d = {"bx": q["center_x"] / W, "height": q["height"] / H, "top": y1 / H, "head": None,
             "lum": float(top.mean()) if top.size else 0.0,
             "sharp": float(np.abs(np.diff(top, axis=1)).mean()) if top.shape[1] > 1 and top.size else 0.0}
        if refine:
            d["head"] = _head(rgb, q["box"])
        out.append(d)
    return out


def _extras_out(ds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tira figurantes: bem mais escuros ou desfocados que a pessoa mais visível do quadro."""
    if not on("figurantes") or len(ds) < 2:
        return ds
    lum, sharp = max(d["lum"] for d in ds), max(d["sharp"] for d in ds)
    return [d for d in ds if d["lum"] >= 0.55 * lum and d["sharp"] >= 0.45 * sharp]


def _x(d: dict[str, Any]) -> float:
    h = d.get("head")
    return (h[0] + h[2]) / 2 if h else d["bx"]


def _y(d: dict[str, Any]) -> float:
    h = d.get("head")
    return h[1] + 0.3 * (h[3] - h[1]) if h else d["top"] + 0.1 * d["height"]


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
        # Só quem tem porte de protagonista no plano (com figurantes ligado, quem passa atrás também sai).
        people = [p for p in people if p.height >= (0.78 if on("figurantes") else 0.6) * big]
    for p in people:
        if p.head is None:  # sem refino: cabeça estimada no terço central do alto do corpo
            x, w = p.cx, 0.12 * p.height
            p.head = [x - w, p.cy - 0.1, x + w, p.cy + 0.2]
    return sorted(people, key=lambda p: p.cx)


def _moving(dets: list[list[dict[str, Any]]], people: list[Person]) -> bool:
    """Plano aberto em que as pessoas não ficam no lugar (andam, câmera na mão, troca de câmera sem corte seco)."""
    n = far = main_far = 0
    centers = [float(np.median(p.bx)) for p in people]

    def away(d: dict[str, Any]) -> bool:
        return min((abs(d["bx"] - c) for c in centers), default=1.0) > 0.07

    for ds in dets:
        for d in ds:
            n += 1
            far += away(d)
        # A pessoa principal (a maior do quadro) fora de todo lugar fixo: é ela que anda.
        main_far += bool(ds) and away(max(ds, key=lambda d: d["height"]))
    return bool(n) and (far / n > 0.3 or main_far / len(dets) > 0.25)


def _scan(video: Path, t0: float, t1: float) -> tuple[list[float], list[tuple[float, list[dict[str, Any]]]], float]:
    """Uma passada: trocas de câmera (todos os quadros) e pessoas a cada amostra e logo após cada troca."""
    cuts: list[float] = []
    samples: list[tuple[float, list[dict[str, Any]]]] = []
    recent: list[float] = []
    every = sample_sec()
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
                next_sample = t + every
    return cuts, samples, fps


def _boxes(p: Person, W: int, H: int) -> tuple[tuple[int, int, int, int], ...]:
    """Rosto inteiro (motor antigo), boca e testa/olhos, dentro da caixa de cabeça+ombros."""
    x1, y1, x2, y2 = p.head  # type: ignore[misc]
    w, h = x2 - x1, y2 - y1

    def box(l: float, t: float, r: float, b: float) -> tuple[int, int, int, int]:
        return int((x1 + l * w) * W), int((y1 + t * h) * H), int((x1 + r * w) * W), int((y1 + b * h) * H)

    return box(0.25, 0.0, 0.75, 0.55), box(0.1, 0.3, 0.9, 0.75), box(0.15, 0.0, 0.85, 0.25)


def _mouth_energy(video: Path, a: float, b: float, people: list[Person]) -> tuple[np.ndarray, np.ndarray]:
    """Movimento de fala de cada pessoa, quadro a quadro, no trecho [a, b] (plano aberto parado)."""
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
                boxes = [_boxes(p, W, H) for p in people]
            if prev is not None:
                diff = np.abs(g - prev)

                def mot(bx: tuple[int, int, int, int]) -> float:
                    x1, y1, x2, y2 = bx
                    return float(diff[max(0, y1):y2, max(0, x1):x2].mean()) if x2 > x1 and y2 > y1 else 0.0

                if on("boca"):
                    # Só a região da boca e do queixo (a caixa larga pega o rosto também de perfil): mão no óculos
                    # e cabeça balançando pesam menos que no rosto inteiro.
                    rows.append([mot(m) for _, m, _ in boxes])
                else:
                    rows.append([mot(face) for face, _, _ in boxes])
                ts.append(t)
            prev = g
    e = np.array(rows)
    return np.array(ts), e


def _voice(video: Path, ts: np.ndarray) -> np.ndarray | None:
    """Energia da voz (RMS) no instante de cada quadro."""
    if not len(ts):
        return None
    a, b = float(ts[0]) - 0.05, float(ts[-1]) + 0.05
    chunks, starts = [], []
    try:
        with av.open(str(video)) as c:
            if not c.streams.audio:
                return None
            s = c.streams.audio[0]
            tb = float(s.time_base)
            res = av.AudioResampler(format="flt", layout="mono", rate=16000)
            c.seek(int(max(0.0, a - 0.5) / tb), stream=s)
            for f in c.decode(s):
                if f.pts is None:
                    continue
                t = float(f.pts * tb)
                if t > b:
                    break
                for r in res.resample(f):
                    chunks.append(r.to_ndarray().reshape(-1))
                    starts.append(t)
    except Exception:
        return None
    if not chunks:
        return None
    sig = np.concatenate(chunks)
    t0 = starts[0]
    half = int(0.02 * 16000)
    out = []
    for t in ts:
        i = int((t - t0) * 16000)
        seg = sig[max(0, i - half):i + half]
        out.append(float(np.sqrt(np.mean(seg ** 2))) if seg.size else 0.0)
    return np.array(out)


def _sync(e: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Correlação de cada pessoa com a voz (boca abre quando a voz sobe), tolerando até 2 quadros de atraso."""
    k = np.ones(3) / 3
    vv = np.convolve(v, k, mode="same")
    best = np.zeros(e.shape[1])
    for i in range(e.shape[1]):
        ee = np.convolve(e[:, i], k, mode="same")
        for lag in range(0, 3):
            x, y = ee[lag:], vv[:len(vv) - lag]
            if len(x) < 5 or x.std() < 1e-6 or y.std() < 1e-6:
                continue
            best[i] = max(best[i], float(np.corrcoef(x, y)[0, 1]))
    return best


def _mask(ts: np.ndarray, spans: list[tuple[float, float]]) -> np.ndarray:
    m = np.zeros(len(ts), dtype=bool)
    for a, b in spans:
        m |= (ts >= a) & (ts <= b)
    return m


_speech_mask = _mask


def _active_speaker(video: Path, a: float, b: float, people: list[Person], speech: list[tuple[float, float]],
                    keep: list[tuple[float, float]] | None = None) -> list[tuple[float, int]]:
    """[(t, índice da pessoa)] — trocas de falante dentro do plano aberto."""
    ts, e = _mouth_energy(video, a, b, people)
    if not len(ts):
        return [(a, 0)]
    talking = _mask(ts, speech)
    if keep and on("editado"):
        talking &= _mask(ts, keep)  # o que saiu na edição não decide quem aparece
    voice = _voice(video, ts) if on("voz") else None
    hop = SPEAKER_WIN / 4 if on("segura") else SPEAKER_WIN / 2
    wins = []
    t = a
    while t < b:
        m = (ts >= t) & (ts < t + SPEAKER_WIN)
        mm = m & talking
        if mm.sum() >= 5:
            score = e[mm].mean(axis=0)
            if voice is not None:
                score = score * (1.0 + 0.5 * np.clip(_sync(e[mm], voice[mm]), 0, None))
            wins.append((t, score))
        elif m.any():
            wins.append((t, None))  # silêncio: mantém quem estava
        t += hop
    talk = [(t, v) for t, v in wins if v is not None]
    if not talk:
        return [(a, int(np.argmax([p.height for p in people])))]
    # Quem começa: quem mais fala no plano inteiro (o início sozinho engana: quem escuta também se mexe, e a frase
    # de quem falava antes do corte ainda está terminando).
    cur = int(np.argmax(np.median([v for _, v in talk], axis=0)))
    out = [(a, cur)]
    if on("segura"):
        since, rival, start = a, None, None
        for t, v in wins:
            best = int(np.argmax(v)) if v is not None else None
            if v is None or best == cur or v[best] < SPEAKER_SWITCH * max(1e-3, v[cur]):
                rival, start = None, None
                continue
            if best != rival:
                rival, start = best, t
            # Vantagem contínua de SWITCH_SEC (contando a largura da janela) e um tempo mínimo no falante atual.
            if t + SPEAKER_WIN - start >= SWITCH_SEC + SPEAKER_WIN / 2 and start - since >= SWITCH_SEC:
                cur, since = best, start
                out.append((max(a, start), cur))
                rival, start = None, None
        return out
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


def _follow(samples: list[tuple[float, list[dict[str, Any]]]]) -> list[tuple[float, float, float, bool]]:
    """Plano com gente andando: segue a pessoa principal e só troca por outra que fique claramente à frente."""
    def score(d: dict[str, Any], ds: list[dict[str, Any]]) -> float:
        lum = max(x["lum"] for x in ds) or 1.0
        sharp = max(x["sharp"] for x in ds) or 1.0
        centre = 1 - min(1.0, abs(_x(d) - 0.5) / 0.7)
        return d["height"] * centre * (d["lum"] / lum) ** 0.5 * (d["sharp"] / sharp) ** 0.5

    pts: list[tuple[float, float, float, bool]] = []
    cur: float | None = None
    rival_since: float | None = None
    acquired = -1e9  # início do plano: a primeira escolha ainda é insegura
    for t, ds in samples:
        ds = _extras_out(ds)
        if not ds:
            continue
        best = max(ds, key=lambda d: score(d, ds))
        same = min(ds, key=lambda d: abs(_x(d) - cur)) if cur is not None else None
        if same is not None and abs(_x(same) - cur) > 0.12:
            same = None  # a pessoa sumiu do quadro (troca de câmera, saiu de cena)
        pick, cut = same, False
        if same is None:
            pick, cut, rival_since = best, cur is not None, None
            acquired = t if cur is None else acquired
        elif best is not same and t - acquired < 3.0 and score(best, ds) >= 1.2 * score(same, ds):
            pick, cut, rival_since = best, True, None  # começo do plano, escolha ainda insegura: corrige já
        elif best is not same and score(best, ds) >= 1.4 * score(same, ds):
            rival_since = t if rival_since is None else rival_since
            if t - rival_since >= SWITCH_SEC:
                pick, cut, rival_since = best, True, None
        else:
            rival_since = None
        cur = _x(pick)
        pts.append((t, cur, _y(pick), cut or not pts))
    # Suaviza o andar (mediana de 3 amostras) sem atravessar os cortes secos.
    out = []
    for i, (t, x, y, cut) in enumerate(pts):
        lo = i - 1 if i > 0 and not cut else i
        hi = i + 1 if i + 1 < len(pts) and not pts[i + 1][3] else i
        out.append((t, float(np.median([p[1] for p in pts[lo:hi + 1]])), y, cut))
    return out


def _gaze(cx: float) -> int:
    """Para onde a pessoa olha num plano fechado: para o lado em que a câmera deixou espaço livre."""
    return 1 if cx < 0.42 else -1 if cx > 0.58 else 0


def analyze(video: Path | str, t0: float, t1: float, speech: list[tuple[float, float]] | None = None,
            keep: list[tuple[float, float]] | None = None) -> dict[str, Any]:
    """Plano de enquadramento do trecho [t0, t1] do vídeo (tempo do arquivo). keep: trechos que ficam no corte."""
    video = Path(video)
    cuts, samples, _fps = _scan(video, t0, t1)
    bounds = [t0, *[c for c in cuts if t0 < c < t1], t1]
    shots = []
    last_cx, last_cy = 0.5, 0.4
    look = on("olhar")
    for a, b in zip(bounds, bounds[1:]):
        dets = [d for t, d in samples if a <= t < b]
        people = _cluster(dets) if dets else []
        if not people:
            shots.append({"start": a, "end": b, "kind": "vazio", "points": [(a, last_cx, last_cy, True)]})
            continue
        if on("anda") and (len(people) >= 3 or _moving(dets, people)) and (len(people) > 1 or max(len(d) for d in dets) > 1):
            pts = _follow([(t, d) for t, d in samples if a <= t < b]) or [(a, people[0].cx, people[0].cy, True)]
            pts[0] = (a, pts[0][1], pts[0][2], True)
            shots.append({"start": a, "end": b, "kind": "movimento", "points": pts})
            last_cx, last_cy = pts[-1][1], pts[-1][2]
            continue
        if len(people) == 1:
            p = people[0]
            shift = THIRD * _gaze(p.cx) if look else 0.0
            pts = [(a, p.cx + shift, p.cy, True)]
            if max(p.bx) - min(p.bx) > 0.12:  # a pessoa anda: acompanha suave (mediana móvel de 3 amostras)
                track = [(t, next((d["bx"] + p.offset for d in ds if abs(d["bx"] + p.offset - p.cx) < 0.25), None))
                         for t, ds in samples if a <= t < b]
                track = [(t, x) for t, x in track if x is not None]
                for i in range(len(track)):
                    xs = [x for _, x in track[max(0, i - 1):i + 2]]
                    pts.append((track[i][0], float(np.median(xs)) + shift, p.cy, False))
            shots.append({"start": a, "end": b, "kind": "fechado", "points": pts})
            last_cx, last_cy = pts[-1][1], p.cy
            continue
        turns = _active_speaker(video, a, b, people, speech or [], keep)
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
