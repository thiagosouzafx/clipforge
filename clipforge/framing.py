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

ENGINE = 4
_ROOT = Path(__file__).resolve().parent.parent
# O detector vem no repositório (vendor/); models/ é a cópia do setup-models. Sem nenhum dos dois o enquadramento
# não roda, e quem chama avisa o usuário (antes a câmera ficava no centro sem ninguém saber).
MODEL_PATHS = (_ROOT / "models" / "tracking" / "yolov5n.onnx", _ROOT / "vendor" / "models" / "yolov5n.onnx")
MODEL = next((p for p in MODEL_PATHS if p.is_file()), MODEL_PATHS[0])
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
    turns: list[float] = field(default_factory=list)  # para que lado o rosto vira, nas amostras refinadas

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


def _skin(rgb: np.ndarray) -> np.ndarray:
    """Máscara de pele (YCrCb), larga o bastante para tons claros e escuros."""
    r, g, b = (rgb[..., i].astype(np.float32) for i in range(3))
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cr = (r - y) * 0.713 + 128
    cb = (b - y) * 0.564 + 128
    return (cr > 136) & (cr < 180) & (cb > 78) & (cb < 130) & (y > 30)


def _face_turn(rgb: np.ndarray, head: list[float] | None) -> float | None:
    """Para que lado o rosto está virado: centro da pele do rosto em relação ao centro da cabeça.

    > 0: olha para a direita da tela; < 0: para a esquerda; perto de 0: de frente. Num rosto de perfil ou 3/4 a
    pele (bochecha, nariz) fica do lado para onde a pessoa olha e o cabelo/orelha do outro. None sem pele bastante."""
    if not head:
        return None
    H, W = rgb.shape[:2]
    x1, y1, x2, y2 = int(head[0] * W), int(head[1] * H), int(head[2] * W), int(head[3] * H)
    w, h = x2 - x1, y2 - y1
    if w < 12 or h < 12:
        return None
    m = _skin(rgb[max(0, y1):max(0, y1) + int(0.55 * h), max(0, x1):x2])
    cols = m.sum(axis=0).astype(np.float32)
    if cols.sum() < 0.04 * m.size or cols.sum() < 20:
        return None
    xs = np.arange(len(cols), dtype=np.float32)
    return float((xs * cols).sum() / cols.sum() / max(1, len(cols)) - 0.5)


def _signature(rgb: np.ndarray, box: list[float]) -> np.ndarray | None:
    """Assinatura de cor da roupa (tronco): reconhece a mesma pessoa de uma amostra para outra."""
    H, W = rgb.shape[:2]
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    crop = rgb[int(y1 + 0.3 * h):int(y1 + 0.75 * h), int(x1 + 0.2 * w):int(x2 - 0.2 * w)]
    if crop.size < 48:
        return None
    q = (crop[::2, ::2] // 64).reshape(-1, 3).astype(np.int32)
    hist = np.bincount(q[:, 0] * 16 + q[:, 1] * 4 + q[:, 2], minlength=64).astype(np.float32)
    return hist / max(1.0, hist.sum())


def _same_look(a: np.ndarray | None, b: np.ndarray | None) -> float:
    """Semelhança de duas assinaturas (0–1; 0,5 quando falta uma delas)."""
    if a is None or b is None:
        return 0.5
    return float(np.sqrt(a * b).sum())  # coeficiente de Bhattacharyya


def _people(rgb: np.ndarray, refine: bool) -> list[dict[str, Any]]:
    """Pessoas no quadro. refine: também acha a cabeça (custa uma detecção a mais por pessoa)."""
    H, W = rgb.shape[:2]
    gray = rgb.mean(axis=2, dtype=np.float32)
    out = []
    for q in detect_persons_in_frame(rgb, conf_threshold=0.3, model_path=MODEL):
        if q["height"] < 0.3 * H:
            continue  # gente pequena no fundo, reflexo, quadro na parede
        x1, y1, x2, y2 = q["box"]
        # Luz e nitidez no meio do alto da caixa (a cabeça), não na largura toda: letreiro e telão atrás de alguém
        # não podem contar como "pessoa iluminada e nítida".
        bw = x2 - x1
        top = gray[max(0, int(y1)):max(0, int(y1)) + max(2, int(0.25 * (y2 - y1))),
                   max(0, int(x1 + 0.3 * bw)):max(1, int(x2 - 0.3 * bw))]
        d = {"bx": q["center_x"] / W, "height": q["height"] / H, "top": y1 / H, "head": None,
             "lum": float(top.mean()) if top.size else 0.0,
             "sharp": float(np.abs(np.diff(top, axis=1)).mean()) if top.shape[1] > 1 and top.size else 0.0,
             "sig": _signature(rgb, q["box"]), "turn": None}
        if refine:
            d["head"] = _head(rgb, q["box"])
            d["turn"] = _face_turn(rgb, d["head"])
        out.append(d)
    return out


def _extras_out(ds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tira figurantes: bem mais escuros ou desfocados que a pessoa mais visível do quadro."""
    if not on("figurantes") or len(ds) < 2:
        return ds
    lum, sharp = max(d["lum"] for d in ds), max(d["sharp"] for d in ds)
    big = max(d["height"] for d in ds)
    # Quem é bem maior que os outros (está na frente) nunca é figurante, mesmo num quadro com algo claro no fundo.
    return [d for d in ds if (d["lum"] >= 0.55 * lum and d["sharp"] >= 0.45 * sharp) or d["height"] >= 0.97 * big
            and sum(x["height"] >= 0.8 * big for x in ds) == 1]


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
            if d.get("turn") is not None:
                hit.turns.append(d["turn"])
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


def _active_speaker_mouth(video: Path, a: float, b: float, people: list[Person], speech: list[tuple[float, float]],
                          keep: list[tuple[float, float]] | None = None) -> list[tuple[float, int]]:
    """[(t, índice da pessoa)] — trocas de falante no plano aberto só pelo movimento da boca (motor anterior)."""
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


LOST_HOLD = 1.5   # s: a pessoa some da detecção (vira, alguém passa na frente) e a câmera espera antes de trocar
RIVAL_SEC = 2.0   # s: outra pessoa claramente mais protagonista por tanto tempo antes de trocar
ACQUIRE_SEC = 3.0
LOOK_SAME = 0.8   # semelhança mínima da roupa para ser a mesma pessoa (outras pessoas ficam em 0,5–0,7)
LOOK_SURE = 0.9


def _follow(samples: list[tuple[float, list[dict[str, Any]]]]) -> list[tuple[float, float, float, bool]]:
    """Plano com gente andando (culto, palco): segue a pessoa principal e não larga dela por quem está atrás.

    A pessoa é reconhecida pela posição E pela cor da roupa. Se ela some numa amostra, a câmera espera LOST_HOLD
    antes de procurar outra; trocar por outra pessoa só se ela for claramente mais protagonista por RIVAL_SEC
    (tamanho, luz e nitidez, sem contar a posição: o pregador que anda para a beira do palco continua sendo ele)."""
    def presence(d: dict[str, Any], ds: list[dict[str, Any]]) -> float:
        lum = max(x["lum"] for x in ds) or 1.0
        sharp = max(x["sharp"] for x in ds) or 1.0
        return d["height"] * (d["lum"] / lum) ** 0.5 * (d["sharp"] / sharp) ** 0.5

    def score(d: dict[str, Any], ds: list[dict[str, Any]]) -> float:  # para escolher no começo do plano
        centre = 1 - min(1.0, abs(_x(d) - 0.5) / 0.7)
        return presence(d, ds) * centre

    pts: list[tuple[float, float, float, bool]] = []
    cur: float | None = None
    ref: np.ndarray | None = None  # assinatura de cor de quem a câmera segue
    lost_since: float | None = None
    rival_since: float | None = None
    acquired = -1e9

    def match(ds: list[dict[str, Any]]) -> dict[str, Any] | None:
        """A mesma pessoa nesta amostra: mesma roupa (assinatura de cor) e perto de onde estava. Com a roupa bem
        parecida aceita mais longe (a câmera panorâmica desloca todo mundo)."""
        best, best_v = None, -1e9
        for d in ds:
            dist = abs(_x(d) - cur)  # type: ignore[operator]
            look = _same_look(d.get("sig"), ref)
            reach = 0.35 if look >= LOOK_SURE else 0.12 + (0.10 if lost_since is not None else 0.0)
            if dist > reach or (ref is not None and look < LOOK_SAME):
                continue
            v = look - 0.5 * dist
            if v > best_v:
                best, best_v = d, v
        return best

    for t, every in samples:
        # Figurantes (escuros/desfocados) não viram alvo novo, mas a pessoa que a câmera já segue é procurada entre
        # todas as detecções: um letreiro claro atrás de alguém no fundo já fez o pregador ser descartado como
        # "figurante" e a câmera ir para o fundo.
        ds = _extras_out(every)
        if not ds:
            if cur is not None and lost_since is None:
                lost_since = t
            continue
        top = max(ds, key=lambda d: score(d, ds))
        cut = False
        if cur is None:
            pick, cut, acquired = top, True, t
        else:
            same = match(every)
            if same is None:
                lost_since = t if lost_since is None else lost_since
                if t - lost_since < LOST_HOLD:
                    pts.append((t, cur, pts[-1][2] if pts else 0.4, False))  # segura onde estava
                    continue
                # Sumiu mesmo: a pessoa mais parecida com ela, senão a principal do quadro.
                pick = max(ds, key=lambda d: _same_look(d.get("sig"), ref) + 0.3 * score(d, ds) / max(1e-6, score(top, ds)))
                cut, rival_since = True, None
            else:
                pick = same
                rival = max(ds, key=lambda d: presence(d, every))
                if top is not same and t - acquired < ACQUIRE_SEC and score(top, every) >= 1.2 * score(same, every):
                    pick, cut = top, True  # começo do plano, escolha ainda insegura: corrige já
                elif (rival is not same and rival["height"] >= 1.15 * same["height"]
                      and presence(rival, every) >= 1.6 * presence(same, every)):
                    # Só quem está na frente (maior) tira a câmera de quem ela segue; luz e nitidez sozinhas não.
                    rival_since = t if rival_since is None else rival_since
                    if t - rival_since >= RIVAL_SEC:
                        pick, cut, rival_since = rival, True, None
                else:
                    rival_since = None
            lost_since = None
        if cut or ref is None:
            ref = pick.get("sig")
        elif pick.get("sig") is not None and ref is not None:
            ref = 0.9 * ref + 0.1 * pick["sig"]  # a luz muda devagar: a referência acompanha
        cur = _x(pick)
        pts.append((t, cur, _y(pick), cut or not pts))
    # Suaviza o andar (mediana de 3 amostras) sem atravessar os cortes secos.
    out = []
    for i, (t, x, y, cut) in enumerate(pts):
        lo = i - 1 if i > 0 and not cut else i
        hi = i + 1 if i + 1 < len(pts) and not pts[i + 1][3] else i
        out.append((t, float(np.median([p[1] for p in pts[lo:hi + 1]])), y, cut))
    return out


TURN_MIN = 0.06  # rosto virado o bastante para contar (fração da largura da cabeça)


def _gaze(cx: float, turns: list[float] | None = None) -> int:
    """Para onde a pessoa olha: 1 = direita da tela, -1 = esquerda, 0 = de frente/sem como saber.

    Pelo rosto (pele deslocada para o lado em que ela olha) quando dá; senão, pelo lado em que a câmera deixou
    espaço livre na frente dela."""
    if turns:
        t = float(np.median(turns))
        if abs(t) >= TURN_MIN:
            return 1 if t > 0 else -1
        if len(turns) >= 2:
            return 0
    return 1 if cx < 0.42 else -1 if cx > 0.58 else 0


def _voice_owner(e: np.ndarray, ts: np.ndarray, turns: list[tuple[float, float, int]],
                 use: np.ndarray) -> dict[int, int]:
    """Cada voz da diarização → a pessoa cuja boca mais se mexe quando só essa voz fala (no plano inteiro)."""
    owner: dict[int, int] = {}
    if e.ndim != 2 or e.shape[1] < 2 or not len(ts):
        return owner
    voices = sorted({v for _, _, v in turns})
    solo = {v: np.zeros(len(ts), dtype=bool) for v in voices}
    for a, b, v in turns:
        solo[v] |= (ts >= a) & (ts <= b)
    count = np.sum([m.astype(int) for m in solo.values()], axis=0) if voices else np.zeros(len(ts), int)
    base = e[use].mean(axis=0) if use.any() else e.mean(axis=0)
    rows = {}
    for v in voices:
        m = solo[v] & (count == 1) & use
        if m.sum() < 20:  # menos de ~0,7 s de fala só dessa voz neste plano: não dá para dizer de quem é
            continue
        rows[v] = e[m].mean(axis=0) / np.maximum(1e-6, base)
    cand = []
    for v, r in rows.items():
        order = np.argsort(r)[::-1]
        cand.append((float(r[order[0]] / max(1e-6, r[order[1]])), v, int(order[0])))
    taken: set[int] = set()
    for margin, v, person in sorted(cand, reverse=True):  # a vantagem mais clara escolhe primeiro
        if margin >= 1.12 and person not in taken:
            owner[v] = person
            taken.add(person)
    return owner


VOICE_MIN_TURN = 0.6   # s: a vez de alguém (pela voz) precisa durar isso para a câmera ir até ele


def _turns_by_voice(a: float, b: float, turns: list[tuple[float, float, int]], owner: dict[int, int],
                    keep: list[tuple[float, float]] | None, start: int) -> list[tuple[float, int]]:
    """Trocas de câmera seguindo a voz: corta para quem começou a falar, se a vez durar VOICE_MIN_TURN."""
    spans: list[list[Any]] = []
    for s0, s1, v in sorted(turns):
        if v not in owner or s1 <= a or s0 >= b:
            continue
        s0, s1 = max(a, s0), min(b, s1)
        if keep and on("editado"):
            inside = sum(max(0.0, min(s1, k1) - max(s0, k0)) for k0, k1 in keep)
            if inside < VOICE_MIN_TURN:
                continue  # essa fala saiu na edição
        if spans and spans[-1][2] == owner[v] and s0 - spans[-1][1] < 0.8:
            spans[-1][1] = max(spans[-1][1], s1)  # mesma pessoa com pausa curta: uma vez só
        else:
            spans.append([s0, s1, owner[v]])
    out = [(a, start)]
    cur = start
    for s0, s1, who in spans:
        if who == cur or s1 - s0 < VOICE_MIN_TURN:
            continue
        out.append((max(a, s0 - 0.1), who))  # corta um instante antes da fala começar
        cur = who
    return out


def _active_speaker(video: Path, a: float, b: float, people: list[Person], speech: list[tuple[float, float]],
                    keep: list[tuple[float, float]] | None = None,
                    voices: list[tuple[float, float, int]] | None = None) -> list[tuple[float, int]]:
    """[(t, índice da pessoa)] — trocas de falante dentro do plano aberto.

    Com a diarização (voices), a voz decide quando a vez muda e a boca decide de quem é cada voz. Sem ela, ou se a
    boca não deixar claro de quem é a voz, decide só a boca, como no motor anterior."""
    if voices:
        ts, e = _mouth_energy(video, a, b, people)
        if len(ts):
            use = _mask(ts, keep) if keep and on("editado") else np.ones(len(ts), dtype=bool)
            owner = _voice_owner(e, ts, voices, use)
            talk = [(s0, s1, v) for s0, s1, v in voices if v in owner and s1 > a and s0 < b]
            if talk:
                total: dict[int, float] = {}
                for s0, s1, v in talk:
                    total[owner[v]] = total.get(owner[v], 0.0) + min(b, s1) - max(a, s0)
                return _turns_by_voice(a, b, voices, owner, keep, max(total, key=lambda k: total[k]))
    return _active_speaker_mouth(video, a, b, people, speech, keep)


def analyze(video: Path | str, t0: float, t1: float, speech: list[tuple[float, float]] | None = None,
            keep: list[tuple[float, float]] | None = None) -> dict[str, Any]:
    """Plano de enquadramento do trecho [t0, t1] do vídeo (tempo do arquivo). keep: trechos que ficam no corte.

    Cada ponto: t, cx (centro do recorte 9:16, já com o rosto no terço), cy, fx (o rosto), gz (para onde olha:
    -1, 0, 1) e wide (1 no plano aberto com duas pessoas, onde cabe a composição de duas câmeras)."""
    video = Path(video)
    cuts, samples, _fps = _scan(video, t0, t1)
    bounds = [t0, *[c for c in cuts if t0 < c < t1], t1]
    shots = []
    last = (0.5, 0.4, 0.5, 0)
    look = on("olhar")
    voices: list[tuple[float, float, int]] | None = None
    voices_done = False
    for a, b in zip(bounds, bounds[1:]):
        dets = [d for t, d in samples if a <= t < b]
        people = _cluster(dets) if dets else []
        if not people:
            shots.append({"start": a, "end": b, "kind": "vazio", "points": [(a, last[0], last[1], True, last[2], last[3])]})
            continue
        if on("anda") and (len(people) >= 3 or _moving(dets, people)) and (len(people) > 1 or max(len(d) for d in dets) > 1):
            pts = _follow([(t, d) for t, d in samples if a <= t < b]) or [(a, people[0].cx, people[0].cy, True)]
            pts[0] = (a, pts[0][1], pts[0][2], True)
            pts6 = [(t, x, y, c, x, 0) for t, x, y, c in pts]
            shots.append({"start": a, "end": b, "kind": "movimento", "points": pts6})
            last = pts6[-1][1], pts6[-1][2], pts6[-1][4], 0
            continue
        if len(people) == 1:
            p = people[0]
            gz = _gaze(p.cx, p.turns) if look else 0
            shift = THIRD * gz
            pts6 = [(a, p.cx + shift, p.cy, True, p.cx, gz)]
            if max(p.bx) - min(p.bx) > 0.12:  # a pessoa anda: acompanha suave (mediana móvel de 3 amostras)
                track = [(t, next((d["bx"] + p.offset for d in ds if abs(d["bx"] + p.offset - p.cx) < 0.25), None))
                         for t, ds in samples if a <= t < b]
                track = [(t, x) for t, x in track if x is not None]
                for i in range(len(track)):
                    xs = [x for _, x in track[max(0, i - 1):i + 2]]
                    fx = float(np.median(xs))
                    pts6.append((track[i][0], fx + shift, p.cy, False, fx, gz))
            shots.append({"start": a, "end": b, "kind": "fechado", "gaze": gz, "points": pts6})
            last = pts6[-1][1], p.cy, pts6[-1][4], gz
            continue
        if not voices_done:  # a diarização só roda se houver plano aberto, e uma vez para o trecho todo
            from . import diarize

            voices, voices_done = diarize.turns(video, t0, t1), True
        turns = _active_speaker(video, a, b, people, speech or [], keep, voices)
        gzs = [(_gaze(q.cx, q.turns) if look else 0) for q in people]
        pts6 = [(t, people[i].cx + THIRD * gzs[i], people[i].cy, True, people[i].cx, gzs[i]) for t, i in turns]
        shots.append({"start": a, "end": b, "kind": "aberto", "people": [round(q.cx, 3) for q in people],
                      "gaze": gzs, "by": "voz" if voices else "boca",
                      "speakers": [[round(t, 3), i] for t, i in turns], "points": pts6})
        last = pts6[-1][1], pts6[-1][2], pts6[-1][4], pts6[-1][5]
    points: list[dict[str, float]] = []
    for shot in shots:
        wide = 1 if shot["kind"] == "aberto" else 0
        for t, cx, cy, cut, fx, gz in shot["points"]:
            if points and cut:  # troca seca: repete o enquadramento anterior até um instante antes
                points.append({**points[-1], "t": round(t - STEP, 3)})
            points.append({"t": round(t, 3), "cx": round(float(cx), 4), "cy": round(float(cy), 4),
                           "fx": round(float(fx), 4), "gz": int(gz), "wide": wide})
        shot["points"] = [[round(t, 3), round(float(x), 4)] for t, x, *_ in shot["points"]]
    points.append({**points[-1], "t": round(t1, 3)})
    out: dict[str, Any] = {"engine": ENGINE, "cuts": cuts, "shots": shots, "points": points}
    if voices:
        out["voices"] = [[a, b, v] for a, b, v in voices]
    return out


def track_hold(points: list[dict[str, Any]], ts: float, key: str, default: Any = 0) -> Any:
    """Valor de degrau (wide, gz): o do último ponto até o instante."""
    val = default
    for p in points:
        if float(p.get("ts", p.get("t", 0.0))) <= ts + 1e-6:
            val = p.get(key, val)
        else:
            break
    return val


def track_at(points: list[dict[str, Any]], ts: float, key: str = "cx") -> float:
    """Valor do enquadramento num instante (interpolação linear; as trocas secas são pontos colados).

    fx (rosto) cai para cx em enquadramentos de motor antigo, que não tinham o campo."""
    def val(p: dict[str, Any]) -> float:
        if key in p:
            return float(p[key])
        return float(p.get("cx", 0.5)) if key == "fx" else 0.4 if key == "cy" else 0.5

    if not points:
        return 0.5 if key in ("cx", "fx") else 0.4
    if ts <= points[0]["ts"]:
        return val(points[0])
    for p, q in zip(points, points[1:]):
        if p["ts"] <= ts <= q["ts"]:
            u = (ts - p["ts"]) / max(1e-6, q["ts"] - p["ts"])
            return val(p) + (val(q) - val(p)) * u
    return val(points[-1])
