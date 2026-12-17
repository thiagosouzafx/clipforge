"""Transições com efeito e som (vindas da skill edvid) e janelas de imagem da tela dividida.

Tudo fica no plano em tempo de FONTE (presentation.transitions / presentation.imageSegments), como os trechos de
zoom: cortar ou mexer nas bordas não perde nada. Aqui se converte para segundos do corte editado.

presentation.transitions = {
    "effect": "off" | "flash" | "whip" | "zoom" | "glitch" | "fade",   # efeito das transições automáticas
    "sound": "auto" | "none" | <nome em SOUNDS>,
    "volume": 0-100,
    "at": {"images": bool, "cameras": bool, "cuts": bool},              # onde entram sozinhas
    "marks": [{"source": t, "effect"?: ..., "sound"?: ...}],            # postas à mão no cursor do painel
    "skip": [{"source": t}],                                            # automáticas tiradas uma a uma no painel
}
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

EFFECTS = ("flash", "whip", "zoom", "glitch", "fade")
EFFECT_LABEL = {"flash": "Flash", "whip": "Chicote", "zoom": "Zoom soco", "glitch": "Glitch", "fade": "Mergulho no preto"}
# Sons em public/sfx/transicoes (gerados do banco _earshot; ver gerar_sons). attack = segundos até o pico,
# para o pico cair no quadro da troca.
SOUNDS: dict[str, dict[str, Any]] = {
    "whoosh": {"bank": "whoosh_fast/tight", "attack": 0.171, "label": "Whoosh"},
    "whoosh-longo": {"bank": "pro_whoosh_big/swell", "attack": 0.337, "label": "Whoosh longo"},
    "swish": {"bank": "swish/bright", "attack": 0.172, "label": "Swish"},
    "estalo": {"bank": "pro_click/snap", "attack": 0.005, "label": "Estalo"},
    "impacto": {"bank": "pro_impact/short", "attack": 0.3, "label": "Impacto"},
    "glitch": {"bank": "glitch/hit", "attack": 0.272, "label": "Glitch"},
    "obturador": {"bank": "shutter/quick", "attack": 0.024, "label": "Obturador"},
    "zip": {"bank": "pro_zip/up", "attack": 0.132, "label": "Zip"},
}
AUTO_SOUND = {"flash": "whoosh", "whip": "swish", "zoom": "impacto", "glitch": "glitch", "fade": "whoosh-longo"}
DEFAULT: dict[str, Any] = {"effect": "off", "sound": "auto", "volume": 35,
                           "at": {"images": True, "cameras": False, "cuts": False}, "marks": [], "skip": []}
MIN_GAP = {"images": 0.4, "cameras": 1.5, "cuts": 2.5, "mark": 0.2}
NEAR = 0.4  # segundos do corte: distância do cursor para achar (e tirar) uma transição
IMAGE_LAYOUTS = ("top", "bottom", "full")


def config_of(clip: dict[str, Any]) -> dict[str, Any]:
    raw = dict((clip.get("presentation") or {}).get("transitions") or {})
    at = {**DEFAULT["at"], **(raw.get("at") or {})}
    return {**DEFAULT, **raw, "at": at, "marks": list(raw.get("marks") or []), "skip": list(raw.get("skip") or [])}


def clean_patch(cur: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Aplica um ajuste do painel à config (validando cada campo)."""
    out = {**cur, "at": dict(cur.get("at") or {}), "marks": list(cur.get("marks") or []),
           "skip": list(cur.get("skip") or [])}
    if "skip" in patch:
        if patch["skip"]:  # do painel só vem a lista vazia: "Restaurar automáticas"
            raise ValueError("Para tirar uma transição automática, use Tirar a do cursor.")
        out["skip"] = []
    if "effect" in patch:
        eff = str(patch["effect"])
        if eff != "off" and eff not in EFFECTS:
            raise ValueError(f"Transição desconhecida: {eff}")
        out["effect"] = eff
    if "sound" in patch:
        snd = str(patch["sound"])
        if snd not in ("auto", "none") and snd not in SOUNDS:
            raise ValueError(f"Som desconhecido: {snd}")
        out["sound"] = snd
    if patch.get("volume") is not None:
        out["volume"] = int(max(0, min(100, float(patch["volume"]))))
    for k, v in (patch.get("at") or {}).items():
        if k in DEFAULT["at"]:
            out["at"][k] = bool(v)
    return out


# --- tempo de fonte <-> tempo do corte -------------------------------------------------------------------------

def src_to_out(ranges: list[dict[str, Any]], t: float) -> float | None:
    cur = 0.0
    for r in ranges:
        a, b = float(r["start"]), float(r["end"])
        if a - 1e-3 <= t <= b + 1e-3:
            return cur + min(max(t, a), b) - a
        cur += b - a
    return None


def out_to_src(ranges: list[dict[str, Any]], t: float) -> float:
    cur = 0.0
    for r in ranges:
        a, b = float(r["start"]), float(r["end"])
        if t <= cur + (b - a) + 1e-6:
            return a + max(0.0, t - cur)
        cur += b - a
    return float(ranges[-1]["end"]) if ranges else t


def span_to_out(ranges: list[dict[str, Any]], a: float, b: float) -> tuple[float, float] | None:
    """Trecho de fonte → (início, fim) no corte; trechos cortados no meio somem do intervalo."""
    cur, o0, o1 = 0.0, None, None
    for r in ranges:
        rs, re_ = float(r["start"]), float(r["end"])
        lo, hi = max(a, rs), min(b, re_)
        if hi > lo:
            o0 = cur + lo - rs if o0 is None else o0
            o1 = cur + hi - rs
        cur += re_ - rs
    return None if o0 is None else (round(o0, 3), round(o1, 3))


def image_windows(clip: dict[str, Any], ranges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """presentation.imageSegments → editData.images (segundos do corte)."""
    out = []
    for i, seg in enumerate((clip.get("presentation") or {}).get("imageSegments") or []):
        if not seg.get("src"):
            continue
        sp = span_to_out(ranges, float(seg["sourceStart"]), float(seg["sourceEnd"]))
        if not sp or sp[1] - sp[0] < 0.4:
            continue
        out.append({"ref": seg.get("id") or f"img-{i}", "src": seg["src"], "start": sp[0], "end": sp[1],
                    "layout": seg.get("layout") if seg.get("layout") in IMAGE_LAYOUTS else "top",
                    **({"credit": seg["credit"]} if seg.get("credit") else {})})
    return out


def _video_cuts(ranges: list[dict[str, Any]], joins: dict[str, Any] | None) -> list[float]:
    from .joins import video_ranges

    cur, cuts = 0.0, []
    for k, (a, b) in enumerate(video_ranges(ranges, joins)):
        if k:
            cuts.append(round(cur, 3))
        cur += b - a
    return cuts


def _camera_cuts(cams: list[float], ranges: list[dict[str, Any]], joins: dict[str, Any] | None) -> list[float]:
    """Trocas de câmera (tempo de fonte, detectadas pelo enquadramento) dentro do que ficou no corte."""
    from .joins import video_ranges

    vr = video_ranges(ranges, joins)
    out = []
    for t in cams:
        t = float(t)
        cur = 0.0
        for a, b in vr:
            if a + 0.2 < t < b - 0.2:
                out.append(round(cur + t - a, 3))
                break
            cur += b - a
    return out


def points(clip: dict[str, Any], ranges: list[dict[str, Any]], *, joins: dict[str, Any] | None = None,
           cams: list[float] | None = None, total: float | None = None) -> list[dict[str, Any]]:
    """Lista final de transições do corte: [{at, effect, sound, volume, attack, src}] em segundos do corte."""
    cfg = config_of(clip)
    total = total if total is not None else sum(float(r["end"]) - float(r["start"]) for r in ranges)
    vol = cfg["volume"] / 100.0

    def item(at: float, effect: str, sound: str | None, kind: str) -> dict[str, Any]:
        snd = AUTO_SOUND[effect] if sound in (None, "auto") else sound
        out = {"at": round(at, 3), "effect": effect, "kind": kind, "volume": round(vol, 3)}
        if snd and snd != "none" and snd in SOUNDS:
            out.update(sound=snd, src=f"sfx/transicoes/{snd}.mp3", attack=SOUNDS[snd]["attack"])
        return out

    cand: list[dict[str, Any]] = []
    for m in cfg["marks"]:
        o = src_to_out(ranges, float(m.get("source", -1)))
        if o is not None:
            eff = m.get("effect") if m.get("effect") in EFFECTS else (cfg["effect"] if cfg["effect"] in EFFECTS else "flash")
            cand.append(item(o, eff, m.get("sound") or cfg["sound"], "mark"))
    eff = cfg["effect"]
    if eff in EFFECTS:
        if cfg["at"].get("images"):
            for w in image_windows(clip, ranges):
                cand.append(item(w["start"], eff, cfg["sound"], "images"))
                if w["end"] < total - 0.3:
                    cand.append(item(w["end"], eff, cfg["sound"], "images"))
        if cfg["at"].get("cameras") and cams:
            cand += [item(t, eff, cfg["sound"], "cameras") for t in _camera_cuts(cams, ranges, joins)]
        if cfg["at"].get("cuts"):
            cand += [item(t, eff, cfg["sound"], "cuts") for t in _video_cuts(ranges, joins)]
    skipped = [o for o in (src_to_out(ranges, float(s.get("source", -1))) for s in cfg["skip"]) if o is not None]
    cand = [c for c in cand if c["kind"] == "mark" or all(abs(c["at"] - o) >= NEAR for o in skipped)]
    # Prioridade: marcadas > imagens > câmeras > emendas; nada a menos do espaço mínimo de outra já aceita.
    order = {"mark": 0, "images": 1, "cameras": 2, "cuts": 3}
    kept: list[dict[str, Any]] = []
    for c in sorted(cand, key=lambda c: (order[c["kind"]], c["at"])):
        if not (0.05 < c["at"] < total - 0.05):
            continue
        if all(abs(c["at"] - k["at"]) >= max(MIN_GAP[c["kind"]], MIN_GAP[k["kind"]]) for k in kept):
            kept.append(c)
    return sorted(kept, key=lambda c: c["at"])


def points_for_job(job: Path, cid: str) -> list[dict[str, Any]]:
    """Transições do corte com o edl e o enquadramento atuais (prévia do painel e render usam esta)."""
    from .clip_editor import _clip, _plan_path, load_edl, preview_dir
    from .joins import joins_of
    from .runtime import read_json

    plan = read_json(_plan_path(job))
    clip = _clip(plan, cid)
    cfg = config_of(clip)
    if cfg["effect"] == "off" and not cfg["marks"]:
        return []
    ranges = load_edl(job, clip)["ranges"]
    cams = None
    if cfg["at"].get("cameras"):
        f = preview_dir(job, cid) / "track-source.json"
        if f.is_file():
            data = read_json(f)
            cams = data.get("cuts") or [s["start"] for s in (data.get("shots") or [])[1:]]
    return points(clip, ranges, joins=joins_of(clip.get("presentation") or {}), cams=cams)


def gerar_sons(dest: Path | None = None) -> list[Path]:
    """Gera public/sfx/transicoes/*.mp3 a partir do banco _earshot (ferramenta de manutenção; precisa de scipy e ffmpeg)."""
    import subprocess
    import tempfile
    import wave

    import numpy as np

    from .sfx import synthesize_earshot_bank

    dest = dest or Path(__file__).resolve().parent.parent / "public" / "sfx" / "transicoes"
    dest.mkdir(parents=True, exist_ok=True)
    made = []
    for name, info in SOUNDS.items():
        y, attack, _ = synthesize_earshot_bank(info["bank"], seed=7)
        pcm = (np.clip(y, -1, 1) * 32767 * 0.9).astype("<i2")
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "s.wav"
            with wave.open(str(wav), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(48000)
                w.writeframes(pcm.tobytes())
            out = dest / f"{name}.mp3"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(wav), "-codec:a", "libmp3lame",
                            "-b:a", "160k", str(out)], check=True)
        print(f"{name}: pico em {attack / 48000:.3f} s")
        made.append(out)
    return made


if __name__ == "__main__":
    gerar_sons()
