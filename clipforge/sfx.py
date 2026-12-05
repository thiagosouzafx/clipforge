"""Geração local determinística e sincronizada de stem SFX (C1) por corte."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import subprocess
import sys
from typing import Any
import wave

import numpy as np

from .jobpaths import work
from .finishing import _has_audio_stream, build_timeline_map
from .runtime import read_json, write_json

SAMPLE_RATE = 48000
CHANNELS = 2
CEILING_DBFS = -6.0
MIN_EVENT_SPACING_S = 0.12

DEFAULT_REL_DB_BY_ROLE: dict[str, float] = {
    "whoosh": -15.0,
    "hit": -14.0,
    "pop": -13.0,
    "tick": -13.0,
    "swell": -18.0,
}

EDIT_STYLE_TO_SFX_ROLE: dict[str, str] = {
    "virada": "whoosh",
    "evidencia": "hit",
    "dialogo": "pop",
    "relato": "swell",
    "cadencia": "tick",
}

EMPHASIS_ROLE_TO_SFX_ROLE: dict[str, str] = {
    "core": "pop",
    "negation": "hit",
    "contrast": "whoosh",
    "number": "tick",
    "accent": "pop",
}


@dataclass(frozen=True)
class SfxEvent:
    """Evento sonoro alinhado a um frame do corte."""

    frame: int
    t_seconds: float
    role: str
    source: str
    label: str = ""
    rel_db: float | None = None
    gain_db: float | None = None
    seed: int = 0
    sound_id: str | None = None


KIT_ROLE_TO_BANK_ID: dict[str, str] = {
    "whoosh": "whoosh_fast/tight",
    "whoosh.short": "whoosh_fast/tight",
    "whoosh.long": "whoosh_big/swell",
    "hit": "pro_impact/short",
    "land": "pro_pop_in/deep",
    "land.light": "fit/land.light/fingertip_book",
    "pop": "pro_pop_in/round",
    "tick": "fit/tick/domino",
    "tick.crisp": "pro_click/tink",
    "tock": "tap/knuckle",
    "click": "fit/click/floss_lid",
    "click.confirm": "pro_notify/ding_2045",
    "snap": "fit/snap/switch_flip",
    "drop": "pro_sub_drop/quick",
    "riser": "pro_riser/air_gate",
    "swell": "whoosh_big/swell",
    "bell": "pluck/kalimba",
    "key": "fit/key/medium",
    "key.space": "fit/key.space/thock_space",
    "key.return": "typing_key/clicky",
    "text": "fit/land.light/finger_phone",
}


def list_sfx_bank(*, kind: str | None = None, category: str | None = None) -> list[dict[str, Any]]:
    """Lista os 252 efeitos disponíveis no banco procedural _earshot."""
    from ._earshot.forge import bank

    items = bank.list(kind=kind, category=category)
    return list(items)


def resolve_earshot_bank_id(role_or_id: str) -> str | None:
    """Resolve role do kit (ex: whoosh.short) ou ID direto do banco (ex: whoosh_fast/tight)."""
    raw = str(role_or_id or "").strip()
    if not raw:
        return None
    if "/" in raw:
        return raw
    return KIT_ROLE_TO_BANK_ID.get(raw.lower())


def synthesize_earshot_bank(
    bank_id: str,
    *,
    sample_rate: int = SAMPLE_RATE,
    seed: int = 0,
    dur: float | None = None,
    apex: float | None = None,
    pitch: str | None = None,
) -> tuple[np.ndarray, int, dict[str, Any]]:
    """Renderiza qualquer efeito do banco _earshot (252 sons) em PCM mono float32 + ponto de ataque."""
    from ._earshot import audio as ear_audio
    from ._earshot.forge import bank

    kw: dict[str, Any] = {}
    if dur is not None:
        kw["dur"] = float(dur)
    if apex is not None:
        kw["apex"] = float(apex)
    if pitch is not None:
        kw["pitch"] = pitch
    y, meta = bank.render(bank_id, seed=seed or None, **kw)
    arr = np.asarray(y, dtype=np.float64)
    mono = arr.mean(axis=1) if arr.ndim == 2 else arr
    if sample_rate != SAMPLE_RATE:
        mono = ear_audio.resample(mono, SAMPLE_RATE, sample_rate, np.float64)
    mono_f32 = mono.astype(np.float32)
    peak = float(np.max(np.abs(mono_f32)))
    if peak > 0:
        mono_f32 *= _db_to_linear(-1.0) / peak
    # Para whoosh/swell alinha pelo pico (apex), para transientes pelo ataque RMS
    if ("whoosh" in bank_id or "swell" in bank_id or "riser" in bank_id) and meta.get("peak_s") is not None:
        attack_sample = min(len(mono_f32) - 1, max(0, int(round(float(meta["peak_s"]) * sample_rate))))
    else:
        attack_sample = _measure_attack_sample(mono_f32, sample_rate)
    return mono_f32, attack_sample, meta


def _db_to_linear(db: float) -> float:
    return float(10.0 ** (db / 20.0))


def _linear_to_db(val: float) -> float:
    return float(20.0 * math.log10(max(val, 1e-7)))


def _raised_cosine_fade(n: int, fade_in: int, fade_out: int) -> np.ndarray:
    env = np.ones(n, dtype=np.float32)
    fi = min(fade_in, n // 2)
    fo = min(fade_out, n - fi)
    if fi > 1:
        t = np.linspace(0.0, math.pi, fi, dtype=np.float32)
        env[:fi] = 0.5 * (1.0 - np.cos(t))
    if fo > 1:
        t = np.linspace(0.0, math.pi, fo, dtype=np.float32)
        env[n - fo :] = 0.5 * (1.0 + np.cos(t))
    return env


def _measure_attack_sample(mono: np.ndarray, sample_rate: int = SAMPLE_RATE) -> int:
    """Encontra o ponto de ataque/ápice acústico (RMS de 5 ms) para alinhar ao frame alvo."""
    win = max(64, int(0.005 * sample_rate))
    sq = mono.astype(np.float64) ** 2
    kernel = np.ones(win, dtype=np.float64) / win
    rms = np.sqrt(np.maximum(np.convolve(sq, kernel, mode="same"), 0.0))
    return int(np.argmax(rms))


def synthesize_sound(
    role: str,
    *,
    sample_rate: int = SAMPLE_RATE,
    seed: int = 0,
    sound_id: str | None = None,
) -> tuple[np.ndarray, int]:
    """Sintetiza um efeito limpo em PCM mono float32 (-1 dBFS peak) e retorna (audio, attack_sample)."""
    target_bank_id = sound_id or (role if ("/" in role or "." in role or role.lower() in KIT_ROLE_TO_BANK_ID) else None)
    if target_bank_id:
        resolved = resolve_earshot_bank_id(target_bank_id) or target_bank_id
        # Mantém fallback analítico para as 5 roles básicas se falhar import/scipy
        if "/" in target_bank_id or "." in target_bank_id or role.lower() not in {"whoosh", "hit", "pop", "tick", "swell"}:
            try:
                mono_b, att_b, _ = synthesize_earshot_bank(resolved, sample_rate=sample_rate, seed=seed)
                return mono_b, att_b
            except Exception as err:
                if role.lower() not in {"whoosh", "hit", "pop", "tick", "swell"}:
                    raise ValueError(f"Efeito SFX desconhecido ou falha ao sintetizar '{role}': {err}") from err

    rng = np.random.default_rng(abs(hash((role, seed))) % (2**31 - 1))
    role_norm = role.lower().strip()

    if role_norm in {"whoosh", "hit", "pop", "tick", "swell"} and sound_id is None:
        # Usa banco _earshot quando disponível para máxima naturalidade mantendo contrato de -1 dBFS e ataque
        bank_id = KIT_ROLE_TO_BANK_ID.get(role_norm)
        if bank_id:
            try:
                mono_b, att_b, _ = synthesize_earshot_bank(bank_id, sample_rate=sample_rate, seed=seed)
                return mono_b, att_b
            except Exception:
                pass

    if role_norm == "whoosh":
        dur = 0.42
        n = int(dur * sample_rate)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float64)
        apex = 0.145
        env = np.where(
            t <= apex,
            (t / apex) ** 2.2,
            np.exp(-((t - apex) / 0.085) ** 1.35),
        )
        noise = rng.standard_normal(n)
        # Filtro passa-faixa variável no tempo via somas ponderadas + corpo tonal suave
        fft_n = np.fft.rfft(noise)
        freqs = np.fft.rfftfreq(n, 1.0 / sample_rate)
        bp = np.exp(-0.5 * ((np.log2(np.maximum(freqs, 20.0)) - math.log2(480.0)) / 1.15) ** 2)
        bp *= (freqs >= 90.0) & (freqs <= 4200.0)
        shaped_noise = np.fft.irfft(fft_n * bp, n=n)
        sweep_freq = 210.0 - 115.0 * np.clip((t - 0.05) / 0.30, 0.0, 1.0)
        phase = 2.0 * math.pi * np.cumsum(sweep_freq) / sample_rate
        sub_body = 0.25 * np.sin(phase)
        mono = (shaped_noise + sub_body) * env * _raised_cosine_fade(n, int(0.015 * sample_rate), int(0.05 * sample_rate))
    elif role_norm == "hit":
        dur = 0.36
        n = int(dur * sample_rate)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float64)
        freq = 54.0 + 96.0 * np.exp(-t / 0.022)
        phase = 2.0 * math.pi * np.cumsum(freq) / sample_rate
        body = np.sin(phase) * np.exp(-t / 0.12)
        click_env = np.exp(-t / 0.008)
        click_noise = rng.standard_normal(n)
        fft_c = np.fft.rfft(click_noise)
        freqs = np.fft.rfftfreq(n, 1.0 / sample_rate)
        fft_c *= (freqs >= 300.0) & (freqs <= 2400.0)
        transient = 0.28 * np.fft.irfft(fft_c, n=n) * click_env
        mono = (0.85 * body + transient) * _raised_cosine_fade(n, 64, int(0.04 * sample_rate))
    elif role_norm == "pop":
        dur = 0.095
        n = int(dur * sample_rate)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float64)
        freq = 290.0 + 420.0 * (1.0 - np.exp(-t / 0.014))
        phase = 2.0 * math.pi * np.cumsum(freq) / sample_rate
        env = np.exp(-t / 0.022) * _raised_cosine_fade(n, 48, int(0.018 * sample_rate))
        mono = (0.78 * np.sin(phase) + 0.22 * np.sin(2.0 * phase)) * env
    elif role_norm == "tick":
        dur = 0.065
        n = int(dur * sample_rate)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float64)
        env = np.exp(-t / 0.011) * _raised_cosine_fade(n, 24, int(0.012 * sample_rate))
        mono = (0.65 * np.sin(2.0 * math.pi * 1380.0 * t) + 0.35 * np.sin(2.0 * math.pi * 2760.0 * t)) * env
    elif role_norm == "swell":
        dur = 0.48
        n = int(dur * sample_rate)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float64)
        apex = 0.24
        env = np.sin(math.pi * (t / dur)) ** 1.6
        tone = (
            0.55 * np.sin(2.0 * math.pi * 220.0 * t)
            + 0.30 * np.sin(2.0 * math.pi * 330.0 * t)
            + 0.15 * np.sin(2.0 * math.pi * 440.0 * t)
        )
        mono = tone * env * _raised_cosine_fade(n, int(0.03 * sample_rate), int(0.05 * sample_rate))
        _ = apex
    else:
        raise ValueError(f"Papel SFX desconhecido: '{role}'.")

    mono_f32 = mono.astype(np.float32)
    peak = float(np.max(np.abs(mono_f32)))
    if peak > 0:
        mono_f32 *= _db_to_linear(-1.0) / peak
    attack_sample = _measure_attack_sample(mono_f32, sample_rate)
    return mono_f32, attack_sample


def is_sfx_enabled_for_clip(plan: dict[str, Any], clip: dict[str, Any]) -> tuple[bool, str]:
    """Determina se o perfil/versão do corte habilita efeitos sonoros (sóbrio começa sem efeitos)."""
    pres = clip.get("presentation", {}) or {}
    if pres.get("sfxEnabled") is False:
        return False, "explicitly_disabled"

    has_explicit_events = bool(pres.get("sfxEvents")) or any(
        isinstance(w, dict) and (w.get("sfx") or w.get("sfxRole"))
        for w in (pres.get("emphasisWords") or [])
    )
    if pres.get("sfxEnabled") is True or has_explicit_events:
        return True, "explicit_sfx_enabled"

    sfx_profile = pres.get("sfxProfile")
    if sfx_profile == "sober":
        return False, "sober_profile_starts_dry"

    schema_ver = str(plan.get("schema_version") or "2.0")
    if schema_ver == "2.0":
        return False, "schema_2.0_backward_compat"

    if sfx_profile in {"subtle", "dynamic"}:
        return bool(pres.get("editStyle")), f"profile_{sfx_profile}"

    preset = pres.get("captionPreset")
    edit_style = pres.get("editStyle")
    if not edit_style:
        return False, "natural_no_treatment"

    # Perfil sóbrio (Widescreen Clean sem pedido expresso de SFX) começa sem efeitos.
    if preset in {None, "widescreen-clean"} and not clip.get("highlight"):
        return False, "sober_widescreen_starts_dry"

    return True, "highlight_or_dynamic_treatment"


def _source_time_to_clip_seconds(
    source_time: float,
    clip_start: float,
    t_map: dict[str, Any] | None,
) -> float | None:
    if t_map and t_map.get("slices"):
        for sl in t_map["slices"]:
            s0 = float(sl["source_start"])
            s1 = float(sl["source_end"])
            if s0 - 0.05 <= source_time <= s1 + 0.05:
                clamped = min(max(source_time, s0), s1)
                return float(sl["output_start"]) + (clamped - s0)
        return None
    return max(0.0, float(source_time) - clip_start)


def extract_sfx_cues(
    plan: dict[str, Any],
    clip: dict[str, Any],
    *,
    t_map: dict[str, Any] | None = None,
    fps: float = 30.0,
) -> tuple[bool, str, list[SfxEvent]]:
    """Extrai eventos aprovados de EditTreatment, palavras marcadas e sfxEvents."""
    enabled, reason = is_sfx_enabled_for_clip(plan, clip)
    if not enabled:
        return False, reason, []

    pres = clip.get("presentation", {}) or {}
    clip_start = float(clip["source_start_seconds"])
    if t_map:
        total_dur = float(t_map["total_duration_seconds"])
    else:
        total_dur = max(0.1, float(clip["source_end_seconds"]) - clip_start)

    candidates: list[tuple[int, SfxEvent]] = []  # (priority, event)

    # 1. Eventos explícitos (prioridade 3)
    for idx, ev in enumerate(pres.get("sfxEvents") or []):
        frame = int(ev["frame"])
        t_sec = frame / fps
        if 0.0 <= t_sec < total_dur:
            candidates.append((
                3,
                SfxEvent(
                    frame=frame,
                    t_seconds=round(t_sec, 4),
                    role=str(ev.get("role") or "pop"),
                    source="sfxEvents",
                    label=str(ev.get("label") or f"ev-{idx}"),
                    rel_db=float(ev["relDb"]) if ev.get("relDb") is not None else None,
                    gain_db=float(ev["gainDb"]) if ev.get("gainDb") is not None else None,
                    seed=idx,
                    sound_id=str(ev["soundId"]) if ev.get("soundId") else None,
                ),
            ))

    # 2. Palavras marcadas em emphasisWords com sfx/sfxRole (prioridade 2)
    for idx, w in enumerate(pres.get("emphasisWords") or []):
        if not (w.get("sfx") or w.get("sfxRole")):
            continue
        t_clip = _source_time_to_clip_seconds(float(w["sourceStart"]), clip_start, t_map)
        if t_clip is None or not (0.0 <= t_clip < total_dur):
            continue
        frame = max(0, round(t_clip * fps))
        role = str(w.get("sfxRole") or EMPHASIS_ROLE_TO_SFX_ROLE.get(str(w.get("role") or "core"), "pop"))
        candidates.append((
            2,
            SfxEvent(
                frame=frame,
                t_seconds=round(frame / fps, 4),
                role=role,
                source="emphasisWord",
                label=str(w.get("word") or ""),
                rel_db=float(w["sfxRelDb"]) if w.get("sfxRelDb") is not None else None,
                seed=100 + idx,
            ),
        ))

    # 3. Cues aprovados de EditTreatment (prioridade 1)
    edit_style = pres.get("editStyle") or {}
    style_name = edit_style.get("style")
    if style_name in EDIT_STYLE_TO_SFX_ROLE:
        default_role = EDIT_STYLE_TO_SFX_ROLE[style_name]
        for idx, cue in enumerate(edit_style.get("cues") or []):
            frame = int(cue["startFrame"])
            t_sec = frame / fps
            if not (0.0 <= t_sec < total_dur):
                continue
            role = "whoosh" if cue.get("cutawayFrame") is not None else default_role
            candidates.append((
                1,
                SfxEvent(
                    frame=frame,
                    t_seconds=round(t_sec, 4),
                    role=role,
                    source=f"editStyle:{style_name}",
                    label=str(cue.get("text") or ""),
                    seed=200 + idx,
                ),
            ))

    # Ordena por tempo e evita colisões no intervalo de espaçamento mínimo
    candidates.sort(key=lambda pair: (pair[1].frame, -pair[0]))
    accepted: list[SfxEvent] = []
    for _prio, ev in candidates:
        if any(abs(ev.t_seconds - prev.t_seconds) < MIN_EVENT_SPACING_S for prev in accepted):
            continue
        accepted.append(ev)

    return bool(accepted), reason, accepted


def _read_speech_mono(
    media_path: Path,
    t_map: dict[str, Any],
    *,
    sample_rate: int = SAMPLE_RATE,
) -> np.ndarray:
    """Lê o áudio mono da fonte correspondente ao mapa temporal (ou zeros se ausente)."""
    total_samples = max(1, int(round(float(t_map["total_duration_seconds"]) * sample_rate)))
    if not media_path.is_file() or not _has_audio_stream(media_path):
        return np.zeros(total_samples, dtype=np.float32)

    slices = t_map.get("slices") or []
    parts: list[np.ndarray] = []
    for sl in slices:
        s_start = float(sl["source_start"])
        s_dur = max(0.05, float(sl["source_end"]) - s_start)
        proc = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error",
                "-ss", f"{s_start:.4f}", "-t", f"{s_dur:.4f}",
                "-i", str(media_path),
                "-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "f32le", "pipe:1",
            ],
            capture_output=True,
            check=True,
            timeout=60,
        )
        arr = np.frombuffer(proc.stdout, dtype=np.float32)
        parts.append(arr)
    combined = np.concatenate(parts) if parts else np.zeros(total_samples, dtype=np.float32)
    if len(combined) < total_samples:
        combined = np.pad(combined, (0, total_samples - len(combined)))
    return combined[:total_samples]


def _speech_reference_db(mono: np.ndarray, t_sec: float | None = None, *, sample_rate: int = SAMPLE_RATE) -> float:
    """Mede nível típico da voz em frames de 50 ms (geral ou janela local antes do evento)."""
    win = max(256, int(0.050 * sample_rate))
    if t_sec is not None:
        end_idx = max(win, min(len(mono), int(round(t_sec * sample_rate))))
        start_idx = max(0, end_idx - sample_rate)
        slice_mono = mono[start_idx:end_idx]
    else:
        slice_mono = mono

    n_blocks = len(slice_mono) // win
    if n_blocks == 0:
        return -20.0
    blocks = slice_mono[: n_blocks * win].reshape(n_blocks, win)
    rms_vals = np.sqrt(np.mean(blocks**2, axis=1))
    dbs = 20.0 * np.log10(np.maximum(rms_vals, 1e-7))
    active = dbs[dbs > -55.0]
    if len(active) == 0:
        return -20.0
    return float(np.median(active))


def _window_peak_50ms_db(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
    win = max(128, int(0.050 * sample_rate))
    if len(samples) < win:
        return _linear_to_db(float(np.sqrt(np.mean(samples**2) + 1e-12)))
    sq = samples.astype(np.float64) ** 2
    kernel = np.ones(win, dtype=np.float64) / win
    rms = np.sqrt(np.maximum(np.convolve(sq, kernel, mode="valid"), 0.0))
    return _linear_to_db(float(np.max(rms)))


def _write_stereo_wav(path: Path, stereo: np.ndarray, sample_rate: int = SAMPLE_RATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(stereo, -1.0, 1.0)
    int16 = (pcm * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(int16.tobytes())


def generate_sfx_stem(
    job_dir: Path | str,
    clip_id: str,
    *,
    clean_disabled: bool = True,
    fps: float = 30.0,
) -> dict[str, Any]:
    """Gera o stem sfx/<clip_id>.wav e relatório JSON sincronizado com a voz."""
    job = Path(job_dir).resolve()
    plan = read_json(job / "edit-plan.json")
    clip = next((c for c in plan["clips"] if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError(f"Corte '{clip_id}' ausente no plano.")

    pres = clip.get("presentation", {}) or {}
    source = (job / plan["source"]["path"]).resolve()
    if pres.get("sourceIntervals"):
        transcript_data = read_json(job / "transcript.json") if (job / "transcript.json").is_file() else None
        t_map = build_timeline_map(
            pres["sourceIntervals"],
            transcript=transcript_data,
            media_path=source if source.is_file() else None,
        )
    else:
        t_map = build_timeline_map([
            {"sourceStart": float(clip["source_start_seconds"]), "sourceEnd": float(clip["source_end_seconds"])}
        ])

    enabled, reason, events = extract_sfx_cues(plan, clip, t_map=t_map, fps=fps)
    sfx_dir = work(job, "sfx")
    sfx_dir.mkdir(parents=True, exist_ok=True)
    wav_path = sfx_dir / f"{clip_id}.wav"
    report_path = sfx_dir / f"{clip_id}.sfx.json"

    if not enabled or not events:
        if clean_disabled and wav_path.exists():
            wav_path.unlink()
        rep = {
            "clip_id": clip_id,
            "version": clip["version"],
            "enabled": False,
            "reason": reason,
            "events": [],
            "stem_path": None,
        }
        write_json(report_path, rep)
        return rep

    total_dur = float(t_map["total_duration_seconds"])
    n_total = max(1, int(round(total_dur * SAMPLE_RATE)))
    speech_mono = _read_speech_mono(source, t_map, sample_rate=SAMPLE_RATE)
    voice_global_db = _speech_reference_db(speech_mono, None, sample_rate=SAMPLE_RATE)

    stem = np.zeros((n_total, CHANNELS), dtype=np.float32)
    placed_rows: list[dict[str, Any]] = []

    for ev in events:
        mono, attack_sample = synthesize_sound(
            ev.role,
            sample_rate=SAMPLE_RATE,
            seed=ev.seed,
            sound_id=ev.sound_id,
        )
        raw_50_db = _window_peak_50ms_db(mono, SAMPLE_RATE)
        local_voice_db = _speech_reference_db(speech_mono, ev.t_seconds, sample_rate=SAMPLE_RATE)
        ref_voice_db = max(voice_global_db, local_voice_db)

        if ev.gain_db is not None:
            gain_db = float(ev.gain_db)
            target_db = raw_50_db + gain_db
        else:
            rel_db = float(ev.rel_db) if ev.rel_db is not None else DEFAULT_REL_DB_BY_ROLE.get(ev.role, -15.0)
            target_db = ref_voice_db + rel_db
            gain_db = target_db - raw_50_db

        # Teto absoluto de segurança para preservar clareza vocal e QC -1 dBTP
        max_sample_db = _linear_to_db(float(np.max(np.abs(mono)))) + gain_db
        if max_sample_db > CEILING_DBFS:
            gain_db -= max_sample_db - CEILING_DBFS

        scaled = mono * _db_to_linear(gain_db)
        target_sample = int(round(ev.frame * SAMPLE_RATE / fps))
        start_sample = target_sample - attack_sample

        src_off = max(0, -start_sample)
        dst_off = max(0, start_sample)
        count = min(len(scaled) - src_off, n_total - dst_off)
        if count <= 0:
            continue

        segment = scaled[src_off : src_off + count]
        stem[dst_off : dst_off + count, 0] += segment
        stem[dst_off : dst_off + count, 1] += segment

        placed_rows.append({
            "frame": ev.frame,
            "t_seconds": ev.t_seconds,
            "role": ev.role,
            "source": ev.source,
            "label": ev.label,
            "attack_offset_ms": round(attack_sample * 1000.0 / SAMPLE_RATE, 2),
            "placed_start_seconds": round(dst_off / SAMPLE_RATE, 4),
            "voice_ref_db": round(ref_voice_db, 2),
            "gain_db": round(gain_db, 2),
            "peak_dbfs": round(_linear_to_db(float(np.max(np.abs(segment)))), 2),
        })

    # Proteção contra soma sobreposta acima do teto
    stem_peak = float(np.max(np.abs(stem)))
    max_lin = _db_to_linear(CEILING_DBFS)
    if stem_peak > max_lin:
        stem *= max_lin / stem_peak

    _write_stereo_wav(wav_path, stem, SAMPLE_RATE)
    stem_sha = sha256(wav_path.read_bytes()).hexdigest()
    rep = {
        "clip_id": clip_id,
        "version": clip["version"],
        "enabled": True,
        "reason": reason,
        "sample_rate": SAMPLE_RATE,
        "duration_seconds": round(total_dur, 4),
        "voice_global_rms_db": round(voice_global_db, 2),
        "stem_path": str(wav_path),
        "stem_sha256": stem_sha,
        "stem_peak_dbfs": round(_linear_to_db(float(np.max(np.abs(stem)))), 2),
        "events": placed_rows,
    }
    write_json(report_path, rep)
    return rep


def measure_sfx_sync(
    audio_or_media_path: Path | str,
    sfx_report_path: Path | str,
    *,
    tolerance_ms: float = 40.0,
) -> dict[str, Any]:
    """Mede o deslocamento temporal real (ms) do pico SFX em relação a cada frame esperado."""
    report = read_json(sfx_report_path)
    events = report.get("events") or []
    if not events:
        return {"passed": True, "checked": 0, "items": [], "max_abs_offset_ms": 0.0}

    proc = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-i", str(audio_or_media_path),
            "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "pipe:1",
        ],
        capture_output=True,
        check=True,
        timeout=60,
    )
    mono = np.frombuffer(proc.stdout, dtype=np.float32)
    win = max(64, int(0.005 * SAMPLE_RATE))
    search_rad = int(0.080 * SAMPLE_RATE)

    items = []
    offsets = []
    for ev in events:
        center = int(round(float(ev["t_seconds"]) * SAMPLE_RATE))
        lo = max(0, center - search_rad)
        hi = min(len(mono), center + search_rad)
        if hi - lo < win:
            items.append({**ev, "offset_ms": None, "ok": False})
            continue
        seg = mono[lo:hi].astype(np.float64) ** 2
        rms = np.sqrt(np.maximum(np.convolve(seg, np.ones(win) / win, mode="same"), 0.0))
        peak_idx = int(np.argmax(rms)) + lo
        offset_ms = round((peak_idx - center) * 1000.0 / SAMPLE_RATE, 2)
        offsets.append(abs(offset_ms))
        items.append({
            "frame": ev["frame"],
            "role": ev["role"],
            "t_seconds": ev["t_seconds"],
            "offset_ms": offset_ms,
            "ok": abs(offset_ms) <= tolerance_ms,
        })

    return {
        "passed": all(it["ok"] for it in items),
        "checked": len(items),
        "tolerance_ms": tolerance_ms,
        "max_abs_offset_ms": round(max(offsets), 2) if offsets else 0.0,
        "items": items,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gera e verifica stems SFX locais por corte.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate")
    p_gen.add_argument("--job-dir", required=True, type=Path)
    p_gen.add_argument("--clip", action="append")

    p_sync = sub.add_parser("sync")
    p_sync.add_argument("--media", required=True, type=Path)
    p_sync.add_argument("--report", required=True, type=Path)
    p_sync.add_argument("--tolerance-ms", type=float, default=40.0)

    p_list = sub.add_parser("list")
    p_list.add_argument("--kind", default=None)
    p_list.add_argument("--category", default=None)

    p_render = sub.add_parser("render")
    p_render.add_argument("sound_id")
    p_render.add_argument("-o", "--output", required=True, type=Path)
    p_render.add_argument("--seed", type=int, default=0)
    p_render.add_argument("--dur", type=float, default=None)
    p_render.add_argument("--apex", type=float, default=None)
    p_render.add_argument("--pitch", default=None)

    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            plan = read_json(args.job_dir / "edit-plan.json")
            target_ids = args.clip or [c["id"] for c in plan["clips"] if c.get("curation_status") == "passed"]
            results = [generate_sfx_stem(args.job_dir, cid) for cid in target_ids]
            print(json.dumps({"status": "executed", "results": results}, ensure_ascii=False, indent=2))
            return 0
        if args.command == "list":
            rows = list_sfx_bank(kind=args.kind, category=args.category)
            print(json.dumps({"count": len(rows), "items": rows}, ensure_ascii=False, indent=2))
            return 0
        if args.command == "render":
            bank_id = resolve_earshot_bank_id(args.sound_id) or args.sound_id
            mono, attack, meta = synthesize_earshot_bank(
                bank_id, seed=args.seed, dur=args.dur, apex=args.apex, pitch=args.pitch
            )
            stereo = np.column_stack([mono, mono])
            args.output.parent.mkdir(parents=True, exist_ok=True)
            _write_stereo_wav(args.output, stereo, SAMPLE_RATE)
            print(json.dumps({
                "status": "executed",
                "sound_id": bank_id,
                "output": str(args.output),
                "attack_ms": round(attack * 1000.0 / SAMPLE_RATE, 2),
                "dur_s": meta.get("dur_s"),
            }, ensure_ascii=False, indent=2))
            return 0
        res = measure_sfx_sync(args.media, args.report, tolerance_ms=args.tolerance_ms)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["passed"] else 1
    except Exception as err:
        print(json.dumps({"status": "failed", "error": str(err)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
