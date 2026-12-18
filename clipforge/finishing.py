"""Finishing engine (Entrega 2 · A1–A6): snap acústico, ganho localizado, cor LOG/HDR->SDR,
QC numérico, áudio master da fonte e micro-J-cut / fades para montagens explícitas.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
import re
import statistics
import subprocess
import tempfile
from typing import Any


FPS_CANONICAL = 30
MAX_FADE_MS = 30.0


class FinishingError(RuntimeError):
    """Erro técnico em operação de acabamento, mixagem, cor ou QC."""


# ---------------------------------------------------------------------------
# A3 · Classificação de cor LOG / HDR / SDR e conversão social BT.709
# ---------------------------------------------------------------------------

def classify_color_profile(stream: dict[str, Any]) -> dict[str, Any]:
    """Classifica espaço de cor do stream com nível de confiança e avisos."""
    primaries = (stream.get("color_primaries") or "").lower().strip() or None
    transfer = (stream.get("color_transfer") or "").lower().strip() or None
    matrix = (stream.get("color_space") or "").lower().strip() or None
    color_range = (stream.get("color_range") or "").lower().strip() or None
    pix_fmt = (stream.get("pix_fmt") or "").lower().strip() or None

    raw_bits = stream.get("bits_per_raw_sample")
    try:
        bit_depth = int(raw_bits) if raw_bits is not None and str(raw_bits).isdigit() else None
    except ValueError:
        bit_depth = None
    if bit_depth is None and pix_fmt:
        if any(tag in pix_fmt for tag in ("10le", "10be", "p010")):
            bit_depth = 10
        elif any(tag in pix_fmt for tag in ("12le", "12be")):
            bit_depth = 12
        else:
            bit_depth = 8

    tags = stream.get("tags") or {}
    handler_meta = " ".join(
        str(tags.get(k, "")) for k in ("handler_name", "encoder", "com.apple.quicktime.camera.identifier")
    ).lower()
    side_data_types = " ".join(str(sd.get("side_data_type", "")).lower() for sd in stream.get("side_data_list") or [])

    warnings: list[str] = []
    log_hints = ("slog", "clog", "vlog", "logc", "dlog", "nlog", "flog")

    if any(hint in handler_meta or hint in side_data_types for hint in log_hints) or (
        transfer in {"linear", "log", "log100", "log316"}
    ):
        profile = "log_camera"
        confidence = "medium" if not any(h in handler_meta for h in log_hints) else "high"
        warnings.append("Perfil LOG de câmera detectado; exige conversão tonal antes da entrega SDR.")
    elif transfer == "smpte2084" or "mastering display" in side_data_types and transfer != "arib-std-b67":
        profile = "hdr_pq"
        confidence = "high" if primaries == "bt2020" else "medium"
        if primaries != "bt2020":
            warnings.append(f"Transferência PQ (smpte2084) com primárias '{primaries or 'ausentes'}'.")
    elif transfer == "arib-std-b67":
        profile = "hdr_hlg"
        confidence = "high" if primaries == "bt2020" else "medium"
        if primaries != "bt2020":
            warnings.append(f"Transferência HLG (arib-std-b67) com primárias '{primaries or 'ausentes'}'.")
    elif primaries in {"bt2020", "smpte432", "smpte431"} or matrix in {"bt2020nc", "bt2020c"}:
        profile = "sdr_wide_gamut"
        confidence = "high" if primaries and transfer else "medium"
        warnings.append("SDR de gama ampla (BT.2020/P3) requer mapeamento de matriz para bt709/tv.")
    elif not primaries and not transfer and not matrix:
        profile = "ambiguous"
        confidence = "low"
        warnings.append("Tags de cor ausentes (primárias, transferência e matriz desconhecidas).")
    elif sum(1 for x in (primaries, transfer, matrix) if x) < 2 or "unknown" in {
        primaries, transfer, matrix
    }:
        profile = "ambiguous"
        confidence = "low"
        warnings.append(
            f"Metadados de cor parciais/ambíguos (primárias={primaries}, transfer={transfer}, matriz={matrix})."
        )
    else:
        profile = "sdr_bt709"
        confidence = "high" if (primaries == "bt709" and transfer == "bt709" and matrix == "bt709") else "medium"
        if color_range == "pc":
            warnings.append("Faixa completa (pc/full) em SDR; normalizar para faixa limitada (tv) na entrega.")

    return {
        "color_primaries": primaries,
        "color_transfer": transfer,
        "color_space": matrix,
        "color_range": color_range,
        "pix_fmt": pix_fmt,
        "bit_depth": bit_depth,
        "color_profile": profile,
        "color_confidence": confidence,
        "color_warnings": warnings,
    }


def _ffmpeg_has_zscale() -> bool:
    try:
        res = subprocess.run(
            ["ffmpeg", "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return " zscale " in res.stdout
    except Exception:
        return False


def social_sdr_color_filter(color_info: dict[str, Any]) -> tuple[str | None, list[str]]:
    """Retorna filtro de pixels (quando conversão é necessária) e flags explícitas bt709/tv."""
    profile = color_info.get("color_profile", "sdr_bt709")
    color_range = color_info.get("color_range")
    output_flags = [
        "-color_primaries", "bt709",
        "-color_trc", "bt709",
        "-colorspace", "bt709",
        "-color_range", "tv",
        "-pix_fmt", "yuv420p",
    ]
    use_zscale = _ffmpeg_has_zscale()

    if profile in {"hdr_pq", "hdr_hlg"}:
        if use_zscale:
            in_trc = "smpte2084" if profile == "hdr_pq" else "arib-std-b67"
            flt = (
                f"zscale=tin={in_trc}:min=bt2020nc:pin=bt2020:t=linear:npl=100,"
                "format=gbrpf32le,"
                "zscale=p=bt709,tonemap=hable:desat=0,"
                "zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
            )
        else:
            flt = "colorspace=all=bt709:iall=bt2020:format=yuv420p:range=tv"
        return flt, output_flags

    if profile == "log_camera":
        # Curva S controlada para trazer perfil flat/log para faixa tonal BT.709 sem lavar sombras/altas
        flt = (
            "eq=contrast=1.18:saturation=1.12:gamma=0.96,"
            "scale=in_range=full:out_range=tv,"
            "format=yuv420p"
        )
        return flt, output_flags

    if profile == "sdr_wide_gamut":
        return "colorspace=all=bt709:iall=bt2020:format=yuv420p:range=tv", output_flags

    if color_range == "pc":
        return "scale=in_range=pc:out_range=tv,format=yuv420p", output_flags

    return None, output_flags


def compare_video_frame_luma(
    preview_or_ref_video: Path | str,
    final_video: Path | str,
    sample_seconds: float = 0.5,
) -> dict[str, Any]:
    """Compara um quadro convertido com o quadro correspondente do vídeo final para validar conversão real de pixels."""
    ref_p = Path(preview_or_ref_video)
    fin_p = Path(final_video)
    width = 320
    height = 180

    def _grab_luma(path: Path) -> bytes:
        res = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-ss", f"{max(0.0, sample_seconds):.3f}",
                "-i", str(path), "-frames:v", "1",
                "-vf", f"scale={width}:{height}:flags=bilinear,format=gray",
                "-f", "rawvideo", "-",
            ],
            capture_output=True,
            check=True,
            timeout=15,
        )
        return res.stdout

    buf_a = _grab_luma(ref_p)
    buf_b = _grab_luma(fin_p)
    n = min(len(buf_a), len(buf_b))
    if n == 0:
        raise FinishingError("Não foi possível decodificar quadro para comparação visual de cor.")

    diffs = [abs(buf_a[i] - buf_b[i]) for i in range(n)]
    mae = sum(diffs) / n
    mean_a = sum(buf_a[:n]) / n
    mean_b = sum(buf_b[:n]) / n
    crushed_ratio = sum(1 for v in buf_b[:n] if v <= 16) / n
    blown_ratio = sum(1 for v in buf_b[:n] if v >= 240) / n
    return {
        "sample_seconds": round(sample_seconds, 3),
        "mae_luma": round(mae, 2),
        "mean_luma_ref": round(mean_a, 2),
        "mean_luma_final": round(mean_b, 2),
        "luma_shift": round(mean_b - mean_a, 2),
        "crushed_black_ratio": round(crushed_ratio, 4),
        "blown_white_ratio": round(blown_ratio, 4),
    }


def verify_sdr_color_output(
    output_video: Path | str,
    reference_video: Path | str | None = None,
    sample_seconds: float = 0.5,
    max_mae_threshold: float = 28.0,
) -> dict[str, Any]:
    """Confere tags bt709/tv no MP4 final e compara quadro real contra a prévia aprovada quando disponível."""
    out_p = Path(output_video)
    probe_raw = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", str(out_p)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=15,
    )
    streams = json.loads(probe_raw.stdout).get("streams", [])
    if not streams:
        raise FinishingError(f"{out_p.name}: nenhum stream de vídeo encontrado para conferir cor.")
    vs = streams[0]
    info = classify_color_profile(vs)
    tags_ok = (
        info["color_primaries"] == "bt709"
        and info["color_transfer"] == "bt709"
        and info["color_space"] == "bt709"
        and info["color_range"] == "tv"
    )
    frame_check: dict[str, Any] | None = None
    frame_ok = True
    if reference_video is not None and Path(reference_video).is_file():
        frame_check = compare_video_frame_luma(reference_video, out_p, sample_seconds=sample_seconds)
        if frame_check["mae_luma"] > max_mae_threshold or abs(frame_check["luma_shift"]) > 22.0:
            frame_ok = False
    return {
        "tags_bt709_tv": tags_ok,
        "stream_color": info,
        "frame_comparison": frame_check,
        "passed": bool(tags_ok and frame_ok),
    }


# ---------------------------------------------------------------------------
# A1 · Snap acústico e proteção de sibilantes/finais suaves
# ---------------------------------------------------------------------------

def _has_audio_stream(media_path: Path | str) -> bool:
    path = Path(media_path)
    if not path.is_file() or path.stat().st_size < 128:
        return False
    try:
        res = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_type", "-of", "json", str(path)],
            capture_output=True,
            text=True,
            timeout=8,
        )
        if res.returncode != 0:
            return False
        data = json.loads(res.stdout)
        return bool(data.get("streams"))
    except Exception:
        return False


def detect_silences(
    media_path: Path | str,
    start_seconds: float,
    end_seconds: float,
    *,
    noise_db: float = -35.0,
    min_duration: float = 0.12,
) -> list[dict[str, float]]:
    """Executa silencedetect em janela delimitada retornando tempos absolutos na fonte."""
    path = Path(media_path)
    if end_seconds <= start_seconds or not _has_audio_stream(path):
        return []
    win_start = max(0.0, float(start_seconds))
    win_dur = max(0.05, float(end_seconds) - win_start)
    cmd = [
        "ffmpeg", "-hide_banner", "-v", "info",
        "-ss", f"{win_start:.3f}", "-t", f"{win_dur:.3f}",
        "-i", str(path),
        "-af", f"silencedetect=noise={noise_db:.1f}dB:d={min_duration:.3f}",
        "-f", "null", "-",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25)
    silences: list[dict[str, float]] = []
    cur_start: float | None = None
    for line in (res.stderr or "").splitlines():
        m_start = re.search(r"silence_start:\s*([-0-9.]+)", line)
        if m_start:
            cur_start = win_start + max(0.0, float(m_start.group(1)))
            continue
        m_end = re.search(r"silence_end:\s*([-0-9.]+)\s*\|\s*silence_duration:\s*([-0-9.]+)", line)
        if m_end:
            s_end = win_start + float(m_end.group(1))
            s_dur = float(m_end.group(2))
            s_start = cur_start if cur_start is not None else max(win_start, s_end - s_dur)
            silences.append({
                "start": round(s_start, 3),
                "end": round(s_end, 3),
                "duration": round(max(0.0, s_end - s_start), 3),
            })
            cur_start = None
    if cur_start is not None:
        silences.append({
            "start": round(cur_start, 3),
            "end": round(win_start + win_dur, 3),
            "duration": round(max(0.0, (win_start + win_dur) - cur_start), 3),
        })
    return silences


def propose_acoustic_snap(
    media_path: Path | str,
    proposed_start: float,
    proposed_end: float,
    *,
    window_seconds: float = 0.85,
    max_snap_delta: float = 0.45,
    pad_before_speech: float = 0.06,
    pad_after_speech: float = 0.08,
) -> dict[str, Any]:
    """Consulta silencedetect perto das bordas e propõe snap acústico inequívoco."""
    path = Path(media_path)
    if not _has_audio_stream(path):
        return {
            "available": False,
            "snapped_start": round(proposed_start, 3),
            "snapped_end": round(proposed_end, 3),
            "start_delta_ms": 0.0,
            "end_delta_ms": 0.0,
            "start_unambiguous": False,
            "end_unambiguous": False,
            "reason": "no_playable_audio",
        }

    start_silences = detect_silences(
        path,
        max(0.0, proposed_start - window_seconds),
        proposed_start + window_seconds,
    )
    end_silences = detect_silences(
        path,
        max(0.0, proposed_end - window_seconds),
        proposed_end + window_seconds,
    )

    # Borda inicial: procura fim de silêncio (início da voz) -> recua pad_before_speech
    start_candidates: list[float] = []
    for s in start_silences:
        # Fim do silêncio precisa estar dentro da janela útil e não no final absoluto da busca
        if s["duration"] >= 0.14 and abs((s["end"] - pad_before_speech) - proposed_start) <= max_snap_delta:
            cand = max(0.0, round(s["end"] - pad_before_speech, 3))
            if cand < proposed_end - 0.5:
                start_candidates.append(cand)

    # Borda final: procura início de silêncio (término da voz) -> avança pad_after_speech para preservar sibilantes
    end_candidates: list[float] = []
    for s in end_silences:
        if s["duration"] >= 0.14 and abs((s["start"] + pad_after_speech) - proposed_end) <= max_snap_delta:
            cand = round(s["start"] + pad_after_speech, 3)
            if cand > proposed_start + 0.5:
                end_candidates.append(cand)

    # Só considera inequívoco quando há exatamente 1 candidato válido próximo ou distância < 120 ms sem competição
    start_unambiguous = len(start_candidates) == 1
    end_unambiguous = len(end_candidates) == 1

    snapped_start = start_candidates[0] if start_candidates else round(proposed_start, 3)
    snapped_end = end_candidates[0] if end_candidates else round(proposed_end, 3)

    if start_candidates and len(start_candidates) > 1:
        start_candidates.sort(key=lambda c: abs(c - proposed_start))
        snapped_start = start_candidates[0]
        if abs(start_candidates[1] - start_candidates[0]) > 0.25:
            start_unambiguous = True

    if end_candidates and len(end_candidates) > 1:
        end_candidates.sort(key=lambda c: abs(c - proposed_end))
        snapped_end = end_candidates[0]
        if abs(end_candidates[1] - end_candidates[0]) > 0.25:
            end_unambiguous = True

    return {
        "available": True,
        "snapped_start": snapped_start,
        "snapped_end": snapped_end,
        "start_delta_ms": round((snapped_start - proposed_start) * 1000.0, 1),
        "end_delta_ms": round((snapped_end - proposed_end) * 1000.0, 1),
        "start_unambiguous": start_unambiguous,
        "end_unambiguous": end_unambiguous,
        "start_candidates": start_candidates,
        "end_candidates": end_candidates,
        "reason": "ok",
    }


def snap_word_tails(
    segments: list[dict[str, Any]],
    media_path: Path | str,
    *,
    tail_threshold: float = 0.70,
    tail_pad: float = 0.055,
    min_word_duration: float = 0.08,
) -> list[dict[str, Any]]:
    """Encurta timestamps com cauda esticada usando evidência acústica preservando sibilantes (/s/, finais suaves)."""
    if not _has_audio_stream(media_path):
        return []
    adjusted: list[dict[str, Any]] = []
    for seg in segments:
        words = seg.get("words") or []
        for wi, w in enumerate(words):
            w_start = float(w.get("source_start", w.get("start", 0.0)))
            w_end = float(w.get("source_end", w.get("end", 0.0)))
            if w_end - w_start < tail_threshold:
                continue
            silences = detect_silences(media_path, w_start + 0.06, w_end + 0.15, noise_db=-38.0, min_duration=0.12)
            for s in silences:
                candidate_end = round(s["start"] + tail_pad, 3)
                if w_start + min_word_duration <= candidate_end < w_end - 0.06:
                    old_end = w_end
                    w["end"] = candidate_end
                    if "source_end" in w:
                        w["source_end"] = candidate_end
                    adjusted.append({
                        "segmentId": seg.get("id"),
                        "wordIndex": wi,
                        "word": w.get("word", ""),
                        "old_end": round(old_end, 3),
                        "new_end": candidate_end,
                    })
                    break
        if words:
            last_end = float(words[-1].get("source_end", words[-1].get("end", seg.get("end", 0.0))))
            if last_end < float(seg.get("source_end", seg.get("end", last_end))):
                seg["end"] = round(last_end, 3)
                if "source_end" in seg:
                    seg["source_end"] = round(last_end, 3)
    return adjusted


# ---------------------------------------------------------------------------
# A2 · Medição e nivelamento localizado de volume (com preservação de apartes)
# ---------------------------------------------------------------------------

def measure_audio_interval(
    media_path: Path | str,
    start_seconds: float,
    end_seconds: float,
) -> dict[str, float]:
    """Mede mean_volume e max_volume (dBFS) em intervalo da fonte via volumedetect."""
    dur = max(0.05, end_seconds - start_seconds)
    res = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-v", "info",
            "-ss", f"{max(0.0, start_seconds):.3f}", "-t", f"{dur:.3f}",
            "-i", str(media_path),
            "-af", "volumedetect", "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )
    stderr = res.stderr or ""
    mean_m = re.search(r"mean_volume:\s*([-0-9.]+)\s*dB", stderr)
    max_m = re.search(r"max_volume:\s*([-0-9.]+)\s*dB", stderr)
    mean_db = float(mean_m.group(1)) if mean_m else -91.0
    max_db = float(max_m.group(1)) if max_m else -91.0
    return {"mean_volume_db": mean_db, "max_volume_db": max_db}


def propose_localized_gains(
    media_path: Path | str,
    phrases: list[dict[str, Any]],
    *,
    max_boost_db: float = 6.0,
    max_cut_db: float = -6.0,
    min_actionable_delta_db: float = 2.0,
    aside_drop_threshold_db: float = -11.0,
    peak_ceiling_db: float = -1.5,
) -> list[dict[str, Any]]:
    """Mede frases em relação ao nível mediano do próprio falante e propõe gain_db seguro."""
    path = Path(media_path)
    if not phrases or not _has_audio_stream(path):
        return []

    measured: list[dict[str, Any]] = []
    by_speaker: dict[str, list[float]] = {}
    for idx, ph in enumerate(phrases):
        st = float(ph["start"])
        en = float(ph["end"])
        if en - st < 0.25:
            continue
        speaker = str(ph.get("speaker") or "default")
        vol = measure_audio_interval(path, st, en)
        row = {
            "index": idx,
            "startSeconds": round(st, 3),
            "endSeconds": round(en, 3),
            "speaker": speaker,
            "text": str(ph.get("text", "")),
            "preserveLow": bool(ph.get("preserve_low") or ph.get("preserveLow") or ph.get("role") == "aside"),
            **vol,
        }
        measured.append(row)
        if not row["preserveLow"] and vol["mean_volume_db"] > -65.0:
            by_speaker.setdefault(speaker, []).append(vol["mean_volume_db"])

    speaker_refs: dict[str, float] = {}
    for spk, vals in by_speaker.items():
        if not vals:
            continue
        sorted_vals = sorted(vals, reverse=True)
        anchor_top = sorted_vals[0]
        typical_vals = [v for v in vals if v >= anchor_top - 10.0]
        speaker_refs[spk] = statistics.median(typical_vals or vals)

    proposals: list[dict[str, Any]] = []
    for row in measured:
        spk = row["speaker"]
        ref_db = speaker_refs.get(spk)
        if ref_db is None or row["mean_volume_db"] <= -65.0:
            continue
        diff_from_ref = row["mean_volume_db"] - ref_db
        is_deliberate_aside = row["preserveLow"] or diff_from_ref <= aside_drop_threshold_db
        if is_deliberate_aside:
            proposals.append({
                "startSeconds": row["startSeconds"],
                "endSeconds": row["endSeconds"],
                "speaker": spk,
                "gainDb": 0.0,
                "measuredRmsDb": round(row["mean_volume_db"], 2),
                "referenceRmsDb": round(ref_db, 2),
                "maxPeakDb": round(row["max_volume_db"], 2),
                "enabled": False,
                "preserveAside": True,
                "reason": "aside_deliberately_low",
            })
            continue

        needed = -diff_from_ref
        if abs(needed) < min_actionable_delta_db:
            continue

        proposed = max(max_cut_db, min(max_boost_db, needed * 0.8))
        headroom = peak_ceiling_db - row["max_volume_db"]
        if proposed > headroom:
            proposed = max(0.0, headroom)
        proposed = round(proposed, 2)
        if abs(proposed) < 0.8:
            continue
        proposals.append({
            "startSeconds": row["startSeconds"],
            "endSeconds": row["endSeconds"],
            "speaker": spk,
            "gainDb": proposed,
            "measuredRmsDb": round(row["mean_volume_db"], 2),
            "referenceRmsDb": round(ref_db, 2),
            "maxPeakDb": round(row["max_volume_db"], 2),
            "enabled": True,
            "preserveAside": False,
            "reason": "speaker_level_match",
        })
    return proposals


def build_volume_filter_expression(
    adjustments: list[dict[str, Any]],
    *,
    clip_start_offset: float = 0.0,
    ramp_seconds: float = 0.08,
) -> str | None:
    """Constrói expressão FFmpeg volume(eval=frame) com rampas suaves e controle de pico."""
    active = [
        adj for adj in adjustments
        if adj.get("enabled", True) and not adj.get("preserveAside", False) and abs(float(adj.get("gainDb", 0.0))) >= 0.1
    ]
    if not active:
        return None
    active = sorted(active, key=lambda item: float(item["startSeconds"]))
    db_terms: list[str] = []
    for adj in active:
        s = max(0.0, float(adj["startSeconds"]) - clip_start_offset)
        e = max(s + 0.05, float(adj["endSeconds"]) - clip_start_offset)
        r = min(ramp_seconds, (e - s) * 0.45)
        gain_db = max(-9.0, min(9.0, float(adj["gainDb"])))
        if r > 0.005:
            env = (
                f"if(lt(t,{s:.3f}),0,"
                f"if(lt(t,{s + r:.3f}),(t-{s:.3f})/{r:.4f},"
                f"if(lt(t,{e - r:.3f}),1,"
                f"if(lt(t,{e:.3f}),({e:.3f}-t)/{r:.4f},0))))"
            )
        else:
            env = f"between(t,{s:.3f},{e:.3f})"
        db_terms.append(f"({gain_db:.3f}*({env}))")
    db_sum = "+".join(db_terms)
    gain_expr = f"pow(10,({db_sum})/20)"
    return (
        f"asetnsamples=n=480:p=0,"
        f"volume='{gain_expr}':eval=frame,"
        f"alimiter=limit=0.891:level=disabled:attack=5:release=60"
    )


def render_localized_audio_preview(
    source_media: Path | str,
    start_seconds: float,
    end_seconds: float,
    adjustments: list[dict[str, Any]],
    output_path: Path | str,
) -> dict[str, Any]:
    """Gera WAV/M4A de prévia com ganhos localizados suavizados e limitador de pico para audição."""
    out = Path(output_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    dur = max(0.2, end_seconds - start_seconds)
    vol_flt = build_volume_filter_expression(adjustments, clip_start_offset=start_seconds)
    cmd = [
        "ffmpeg", "-v", "error", "-y",
        "-ss", f"{max(0.0, start_seconds):.3f}", "-t", f"{dur:.3f}",
        "-i", str(source_media), "-vn",
    ]
    if vol_flt:
        cmd.extend(["-af", vol_flt])
    cmd.extend(["-ar", "48000", "-ac", "2", str(out)])
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)
    return {"preview_audio": str(out), "filter_applied": bool(vol_flt), "filter": vol_flt}


# ---------------------------------------------------------------------------
# A6 · Montagem interna explícita: TimelineMap, fades <= 30 ms e micro-J-cut
# ---------------------------------------------------------------------------

@dataclass
class TimelineSlice:
    index: int
    source_start: float
    source_end: float
    output_start: float
    output_end: float
    fade_in_ms: float = 0.0
    fade_out_ms: float = 0.0
    j_cut_frames: int = 0
    j_cut_seconds: float = 0.0
    j_cut_reason: str = "none"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _words_in_window(transcript: dict[str, Any] | None, start: float, end: float) -> list[dict[str, Any]]:
    if not transcript:
        return []
    found: list[dict[str, Any]] = []
    for seg in transcript.get("segments", []):
        for w in seg.get("words") or []:
            ws = float(w.get("source_start", w.get("start", 0.0)))
            we = float(w.get("source_end", w.get("end", 0.0)))
            if we > start and ws < end:
                found.append({"word": w.get("word", ""), "start": ws, "end": we, "segment_text": seg.get("text", "")})
    return found


def _is_question_before_boundary(transcript: dict[str, Any] | None, boundary_source_sec: float) -> bool:
    if not transcript:
        return False
    for seg in transcript.get("segments", []):
        se = float(seg.get("source_end", seg.get("end", 0.0)))
        if abs(se - boundary_source_sec) <= 0.45 and seg.get("text", "").strip().endswith("?"):
            return True
        for w in seg.get("words") or []:
            we = float(w.get("source_end", w.get("end", 0.0)))
            if abs(we - boundary_source_sec) <= 0.35 and str(w.get("word", "")).strip().endswith("?"):
                return True
    return False


def merge_contiguous(source_intervals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Junta intervalos colados (um termina onde o seguinte começa: divisão manual de bloco no painel).

    A divisão só separa blocos para zoom, transição e enquadramento; o áudio e a imagem seguem contínuos. Montar o
    master com uma fatia só evita uma emenda (e um possível estalo) no meio da fala."""
    out: list[dict[str, Any]] = []
    for raw in source_intervals:
        s = float(raw.get("sourceStart", raw.get("source_start", 0.0)))
        if out:
            prev = out[-1]
            pe = float(prev.get("sourceEnd", prev.get("source_end", 0.0)))
            if abs(s - pe) < 1e-3:
                e = float(raw.get("sourceEnd", raw.get("source_end", 0.0)))
                merged = {k: v for k, v in prev.items() if k != "source_end"}
                merged["sourceEnd"] = e
                out[-1] = merged
                continue
        out.append(dict(raw))
    return out


def build_timeline_map(
    source_intervals: list[dict[str, Any]],
    *,
    transcript: dict[str, Any] | None = None,
    media_path: Path | str | None = None,
    fps: int = FPS_CANONICAL,
    fade_ms: float = 24.0,
    desired_j_cut_frames: int = 4,
) -> dict[str, Any]:
    """Constrói mapa temporal linear de montagem explícita preservando origem, fades <=30ms e J-cut seguro."""
    if not source_intervals:
        raise ValueError("Informe ao menos um intervalo de origem para montagem.")
    source_intervals = merge_contiguous(source_intervals)
    clamped_fade_ms = min(MAX_FADE_MS, max(0.0, float(fade_ms)))
    clamped_j_frames = min(5, max(0, int(desired_j_cut_frames)))

    slices: list[TimelineSlice] = []
    cursor = 0.0
    splice_times: list[float] = []

    for idx, raw in enumerate(source_intervals):
        s_start = float(raw.get("sourceStart", raw.get("source_start", 0.0)))
        s_end = float(raw.get("sourceEnd", raw.get("source_end", 0.0)))
        if s_end <= s_start:
            raise ValueError(f"Intervalo {idx} inválido: {s_start} >= {s_end}")

        j_frames = 0
        j_sec = 0.0
        j_reason = "first_slice" if idx == 0 else "zeroed"

        if idx > 0:
            prev_slice = slices[-1]
            splice_times.append(round(cursor, 4))
            candidate_j_frames = int(raw.get("jCutFrames", clamped_j_frames))
            candidate_j_frames = min(5, max(0, candidate_j_frames))
            candidate_j_sec = candidate_j_frames / fps

            prev_speaker = source_intervals[idx - 1].get("speaker")
            cur_speaker = raw.get("speaker")
            speaker_changed = bool(prev_speaker and cur_speaker and prev_speaker != cur_speaker)
            is_qa = (
                bool(raw.get("preserveQaTiming"))
                or source_intervals[idx - 1].get("kind") == "question"
                or _is_question_before_boundary(transcript, prev_slice.source_end)
            )
            if is_qa or speaker_changed:
                j_frames = 0
                j_reason = "zeroed_qa_or_speaker_turn"
            elif candidate_j_frames > 0 and candidate_j_sec < (s_end - s_start) * 0.25:
                # Testa se antecipação de áudio colidiria com palavras ativas na saída anterior ou na entrada seguinte
                lead_words = _words_in_window(transcript, max(0.0, s_start - candidate_j_sec), s_start)
                tail_words = _words_in_window(transcript, max(0.0, prev_slice.source_end - candidate_j_sec), prev_slice.source_end)
                overlaps_word = bool(lead_words or tail_words)
                if overlaps_word:
                    # Reduz passo a passo até encontrar margem livre ou zerar
                    found_safe = 0
                    for f in range(candidate_j_frames - 1, 0, -1):
                        sec_try = f / fps
                        if not _words_in_window(transcript, max(0.0, s_start - sec_try), s_start) and not _words_in_window(
                            transcript, max(0.0, prev_slice.source_end - sec_try), prev_slice.source_end
                        ):
                            found_safe = f
                            break
                    j_frames = found_safe
                    j_reason = "reduced_word_overlap" if found_safe > 0 else "zeroed_word_overlap"
                else:
                    # Confere margem acústica se áudio real disponível
                    acoustic_ok = True
                    if media_path and _has_audio_stream(media_path):
                        sil = detect_silences(
                            media_path, max(0.0, s_start - 0.35), s_start + 0.05, noise_db=-34.0, min_duration=0.06
                        )
                        acoustic_ok = any(item["end"] >= s_start - 0.04 for item in sil)
                    j_frames = candidate_j_frames if acoustic_ok else 0
                    j_reason = "applied_j_cut" if j_frames > 0 else "zeroed_no_acoustic_headroom"

            j_sec = round(j_frames / fps, 4)

        dur = s_end - s_start
        fade_in = clamped_fade_ms if idx > 0 else min(15.0, clamped_fade_ms)
        fade_out = clamped_fade_ms if idx < len(source_intervals) - 1 else min(15.0, clamped_fade_ms)
        slices.append(
            TimelineSlice(
                index=idx,
                source_start=round(s_start, 4),
                source_end=round(s_end, 4),
                output_start=round(cursor, 4),
                output_end=round(cursor + dur, 4),
                fade_in_ms=fade_in,
                fade_out_ms=fade_out,
                j_cut_frames=j_frames,
                j_cut_seconds=j_sec,
                j_cut_reason=j_reason,
            )
        )
        cursor += dur

    return {
        "total_duration_seconds": round(cursor, 4),
        "fade_ms": clamped_fade_ms,
        "splice_times": splice_times,
        "slices": [s.to_dict() for s in slices],
    }


def _map_source_time(source_t: float, slices: list[dict[str, Any]]) -> float | None:
    for sl in slices:
        if sl["source_start"] - 0.005 <= source_t <= sl["source_end"] + 0.005:
            local = max(0.0, min(sl["source_end"] - sl["source_start"], source_t - sl["source_start"]))
            return round(sl["output_start"] + local, 3)
    return None


def remap_subtitles_for_timeline(
    segments: list[dict[str, Any]],
    timeline_map: dict[str, Any],
) -> list[dict[str, Any]]:
    """Recalcula timestamps de segmentos e palavras para a linha do tempo montada."""
    slices = timeline_map["slices"]
    remapped: list[dict[str, Any]] = []
    for seg in segments:
        s_start = float(seg.get("source_start", seg.get("start", 0.0)))
        s_end = float(seg.get("source_end", seg.get("end", 0.0)))
        for sl in slices:
            ov_start = max(s_start, sl["source_start"])
            ov_end = min(s_end, sl["source_end"])
            if ov_end <= ov_start + 0.02:
                continue
            out_s = round(sl["output_start"] + (ov_start - sl["source_start"]), 3)
            out_e = round(sl["output_start"] + (ov_end - sl["source_start"]), 3)
            new_words: list[dict[str, Any]] = []
            for w in seg.get("words") or []:
                ws = float(w.get("source_start", w.get("start", 0.0)))
                we = float(w.get("source_end", w.get("end", 0.0)))
                if we > sl["source_start"] and ws < sl["source_end"]:
                    cw_s = max(ws, sl["source_start"])
                    cw_e = min(we, sl["source_end"])
                    if cw_e > cw_s:
                        mapped_ws = round(sl["output_start"] + (cw_s - sl["source_start"]), 3)
                        mapped_we = round(sl["output_start"] + (cw_e - sl["source_start"]), 3)
                        new_words.append({
                            **w,
                            "start": mapped_ws,
                            "end": mapped_we,
                        })
            if not new_words and (seg.get("words") or []):
                continue
            remapped.append({
                "id": seg["id"],
                "start": out_s,
                "end": out_e,
                "text": " ".join(w["word"].strip() for w in new_words) if new_words else seg.get("text", ""),
                "words": new_words,
            })
    return remapped


def remap_presentation_for_timeline(
    presentation: dict[str, Any],
    timeline_map: dict[str, Any],
    *,
    fps: int = FPS_CANONICAL,
) -> dict[str, Any]:
    """Recalcula coverFrame, cues de editStyle e emphasisWords pelo mapa temporal final."""
    slices = timeline_map["slices"]
    first_source_start = slices[0]["source_start"]
    total_frames = max(1, round(timeline_map["total_duration_seconds"] * fps))
    updated = dict(presentation)

    if "coverFrame" in presentation:
        orig_source_cover = first_source_start + (presentation["coverFrame"] / fps)
        mapped_cover_sec = _map_source_time(orig_source_cover, slices)
        if mapped_cover_sec is None:
            mapped_cover_sec = 0.0
        updated["coverFrame"] = min(total_frames - 1, max(0, round(mapped_cover_sec * fps)))

    if "editStyle" in presentation:
        edit = dict(presentation["editStyle"])
        new_cues = []
        for cue in edit.get("cues", []):
            cs = first_source_start + (cue["startFrame"] / fps)
            ce = first_source_start + (cue["endFrame"] / fps)
            ms = _map_source_time(cs, slices)
            me = _map_source_time(ce, slices)
            if ms is not None and me is not None and ms < me:
                sf = max(0, round(ms * fps))
                ef = min(total_frames, round(me * fps))
                if sf < ef:
                    new_cues.append({**cue, "startFrame": sf, "endFrame": ef})
        if new_cues:
            edit["cues"] = new_cues
            updated["editStyle"] = edit
        else:
            updated.pop("editStyle", None)

    if "emphasisWords" in presentation:
        new_emph = []
        for item in presentation["emphasisWords"]:
            mapped_sec = _map_source_time(float(item["sourceStart"]), slices)
            if mapped_sec is not None:
                new_emph.append({**item, "sourceStart": mapped_sec})
        if new_emph:
            updated["emphasisWords"] = new_emph
        else:
            updated.pop("emphasisWords", None)

    return updated


# ---------------------------------------------------------------------------
# A5 · Montagem do áudio master da fonte e checagem de sincronismo (início/meio/fim)
# ---------------------------------------------------------------------------

def _measure_window_sync_offset(
    ref_wav: Path,
    test_wav: Path,
    ref_window_start: float,
    test_window_start: float,
    window_duration: float = 2.0,
    max_lag_seconds: float = 0.12,
) -> dict[str, Any]:
    """Estima deslocamento temporal (test - ref em ms) por correlação de envelope RMS em janela."""
    sr = 2000

    def _read_pcm16(path: Path, st: float) -> list[int]:
        res = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-ss", f"{max(0.0, st):.3f}",
                "-t", f"{window_duration:.3f}", "-i", str(path),
                "-ar", str(sr), "-ac", "1", "-f", "s16le", "-",
            ],
            capture_output=True,
            check=True,
            timeout=15,
        )
        raw = res.stdout
        count = len(raw) // 2
        if count == 0:
            return []
        return [abs(int.from_bytes(raw[2 * i:2 * i + 2], "little", signed=True)) for i in range(count)]

    a = _read_pcm16(ref_wav, ref_window_start)
    b = _read_pcm16(test_wav, test_window_start)
    n = min(len(a), len(b))
    if n < 200 or max(a[:n]) == 0 or max(b[:n]) == 0:
        return {"lag_ms": 0.0, "confidence": 0.0, "evaluable": False}

    # Downsample para passos de 5 ms (10 amostras @ 2kHz) para correlação rápida e robusta
    step = 10
    ea = [sum(a[i:i + step]) / step for i in range(0, n - step, step)]
    eb = [sum(b[i:i + step]) / step for i in range(0, n - step, step)]
    m = len(ea)
    mean_ea = sum(ea) / m
    mean_eb = sum(eb) / m
    ca = [x - mean_ea for x in ea]
    cb = [x - mean_eb for x in eb]
    std_a = math.sqrt(sum(x * x for x in ca) / max(1, m))
    # Se o sinal é constante/estacionário (ex.: tom senoidal contínuo), o envelope não carrega transientes para correlação temporal
    if mean_ea <= 1e-6 or (std_a / mean_ea) < 0.08:
        return {"lag_ms": 0.0, "confidence": 0.0, "evaluable": False}

    max_shift_bins = max(1, int((max_lag_seconds * sr) / step))
    best_lag = 0
    best_corr = float("-inf")
    for lag in range(-max_shift_bins, max_shift_bins + 1):
        dot = 0.0
        na = 0.0
        nb = 0.0
        for i in range(m):
            j = i + lag
            if 0 <= j < m:
                dot += ca[i] * cb[j]
                na += ca[i] * ca[i]
                nb += cb[j] * cb[j]
        denom = math.sqrt(na * nb)
        corr = (dot / denom) if denom > 0 else 0.0
        if corr > best_corr:
            best_corr = corr
            best_lag = lag
    return {
        "lag_ms": round(best_lag * (step / sr) * 1000.0, 2),
        "confidence": round(max(0.0, best_corr), 3),
        "evaluable": best_corr >= 0.40,
    }


def measure_av_sync(
    reference_media: Path | str,
    final_media: Path | str,
    expected_duration: float,
    *,
    reference_offset_seconds: float = 0.0,
    max_drift_ms: float = 45.0,
) -> dict[str, Any]:
    """Mede sincronismo audiovisual (PTS e envelope acústico) no começo, meio e fim."""
    ref_p = Path(reference_media)
    fin_p = Path(final_media)
    probe_res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(fin_p)],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    pdata = json.loads(probe_res.stdout)
    vs = next((s for s in pdata["streams"] if s["codec_type"] == "video"), {})
    as_ = next((s for s in pdata["streams"] if s["codec_type"] == "audio"), {})
    v_start = float(vs.get("start_time") or 0.0)
    a_start = float(as_.get("start_time") or 0.0)
    v_dur = float(vs.get("duration") or pdata["format"].get("duration") or 0.0)
    a_dur = float(as_.get("duration") or v_dur)
    pts_offset_ms = round((a_start - v_start) * 1000.0, 2)
    dur_drift_ms = round((a_dur - v_dur) * 1000.0, 2)

    start_res = {"lag_ms": 0.0, "confidence": 0.0, "evaluable": False}
    mid_res = {"lag_ms": 0.0, "confidence": 0.0, "evaluable": False}
    end_res = {"lag_ms": 0.0, "confidence": 0.0, "evaluable": False}
    if _has_audio_stream(ref_p) and _has_audio_stream(fin_p):
        win = min(1.5, max(0.3, expected_duration * 0.25))
        start_t = 0.05
        mid_t = max(0.05, (expected_duration * 0.5) - (win * 0.5))
        end_t = max(0.05, expected_duration - win - 0.05)
        start_res = _measure_window_sync_offset(ref_p, fin_p, reference_offset_seconds + start_t, start_t, win)
        mid_res = _measure_window_sync_offset(ref_p, fin_p, reference_offset_seconds + mid_t, mid_t, win)
        end_res = _measure_window_sync_offset(ref_p, fin_p, reference_offset_seconds + end_t, end_t, win)

    evaluable_lags = [abs(r["lag_ms"]) for r in (start_res, mid_res, end_res) if r["evaluable"]]
    worst_ms = max([abs(pts_offset_ms), abs(dur_drift_ms), *evaluable_lags])
    return {
        "pts_offset_ms": pts_offset_ms,
        "duration_drift_ms": dur_drift_ms,
        "start_sync_ms": start_res["lag_ms"],
        "middle_sync_ms": mid_res["lag_ms"],
        "end_sync_ms": end_res["lag_ms"],
        "evaluable_windows": sum(1 for r in (start_res, mid_res, end_res) if r["evaluable"]),
        "max_abs_drift_ms": round(worst_ms, 2),
        "passed": worst_ms <= max_drift_ms,
    }


def _parse_loudnorm_json(stderr: str) -> dict[str, Any] | None:
    m = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr, re.S)
    if not m:
        return None
    try:
        return json.loads(m[-1])
    except json.JSONDecodeError:
        return None


def assemble_master_audio(
    source_video: Path | str,
    timeline_map: dict[str, Any],
    output_wav: Path | str,
    *,
    localized_gains: list[dict[str, Any]] | None = None,
    sfx_wav: Path | str | None = None,
    target_lufs: float = -14.0,
    target_tp: float = -1.0,
) -> dict[str, Any]:
    """Monta áudio master direto da fonte no mapa temporal aprovado, com ganhos, fades, sfx e loudnorm 2-pass."""
    out = Path(output_wav).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    slices = timeline_map["slices"]

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        voice_wav = tmp / "voice_stitched.wav"

        if len(slices) == 1:
            sl = slices[0]
            dur = sl["source_end"] - sl["source_start"]
            af_chain = []
            if localized_gains:
                vf = build_volume_filter_expression(localized_gains, clip_start_offset=sl["source_start"])
                if vf:
                    af_chain.append(vf)
            if sl["fade_in_ms"] > 0:
                af_chain.append(f"afade=t=in:st=0:d={sl['fade_in_ms'] / 1000.0:.4f}")
            if sl["fade_out_ms"] > 0 and dur > 0.1:
                af_chain.append(f"afade=t=out:st={max(0.0, dur - sl['fade_out_ms'] / 1000.0):.4f}:d={sl['fade_out_ms'] / 1000.0:.4f}")
            cmd = [
                "ffmpeg", "-v", "error", "-y",
                "-ss", f"{sl['source_start']:.4f}", "-t", f"{dur:.4f}",
                "-i", str(source_video), "-vn",
            ]
            if af_chain:
                cmd.extend(["-af", ",".join(af_chain)])
            cmd.extend(["-ar", "48000", "-ac", "2", "-c:a", "pcm_f32le", str(voice_wav)])
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)
        else:
            inputs: list[str] = []
            parts: list[str] = []
            labels: list[str] = []
            for idx, sl in enumerate(slices):
                # Inclui antecipação de micro-J-cut sem destruir duração do slice
                lead = sl.get("j_cut_seconds", 0.0)
                ext_start = max(0.0, sl["source_start"] - lead)
                dur = sl["source_end"] - ext_start
                inputs.extend(["-ss", f"{ext_start:.4f}", "-t", f"{dur:.4f}", "-i", str(source_video)])
                fade_in_s = max(0.004, sl["fade_in_ms"] / 1000.0)
                fade_out_s = max(0.004, sl["fade_out_ms"] / 1000.0)
                filters = [
                    "aresample=48000",
                    f"afade=t=in:st=0:d={fade_in_s:.4f}",
                    f"afade=t=out:st={max(0.0, dur - fade_out_s):.4f}:d={fade_out_s:.4f}",
                ]
                lbl = f"a{idx}"
                parts.append(f"[{idx}:a]{','.join(filters)}[{lbl}]")
                labels.append(f"[{lbl}]")

            if any(sl.get("j_cut_seconds", 0.0) > 0 for sl in slices[1:]):
                # Combina usando adelay exato no output_start - lead e crossfade de até 30 ms
                delayed_parts: list[str] = []
                delayed_labels: list[str] = []
                for idx, sl in enumerate(slices):
                    lead = sl.get("j_cut_seconds", 0.0)
                    dur = sl["source_end"] - max(0.0, sl["source_start"] - lead)
                    delay_ms = max(0, round((sl["output_start"] - lead) * 1000.0))
                    fade_in_s = max(0.004, sl["fade_in_ms"] / 1000.0)
                    fade_out_s = max(0.004, sl["fade_out_ms"] / 1000.0)
                    dl = f"d{idx}"
                    delayed_parts.append(
                        f"[{idx}:a]aresample=48000,"
                        f"afade=t=in:st=0:d={fade_in_s:.4f},"
                        f"afade=t=out:st={max(0.0, dur - fade_out_s):.4f}:d={fade_out_s:.4f},"
                        f"adelay={delay_ms}|{delay_ms}[{dl}]"
                    )
                    delayed_labels.append(f"[{dl}]")
                mix = (
                    "".join(delayed_labels)
                    + f"amix=inputs={len(delayed_labels)}:normalize=0:dropout_transition=0[voice_mix]"
                )
                filter_complex = ";".join([*delayed_parts, mix])
                cmd = [
                    "ffmpeg", "-v", "error", "-y", *inputs,
                    "-filter_complex", filter_complex, "-map", "[voice_mix]",
                    "-t", f"{timeline_map['total_duration_seconds']:.4f}",
                    "-ar", "48000", "-ac", "2", "-c:a", "pcm_f32le", str(voice_wav),
                ]
            else:
                filter_complex = ";".join(parts) + ";" + "".join(labels) + f"concat=n={len(labels)}:v=0:a=1[voice_cat]"
                cmd = ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", filter_complex, "-map", "[voice_cat]", "-ar", "48000", "-ac", "2", "-c:a", "pcm_f32le", str(voice_wav)]
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=90)

        pre_norm_wav = voice_wav
        if sfx_wav and Path(sfx_wav).is_file():
            mixed_wav = tmp / "voice_plus_sfx.wav"
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y",
                    "-i", str(voice_wav), "-i", str(sfx_wav),
                    "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=first:normalize=0[m]",
                    "-map", "[m]", "-ar", "48000", "-ac", "2", "-c:a", "pcm_f32le", str(mixed_wav),
                ],
                check=True,
                capture_output=True,
                text=True,
                timeout=60,
            )
            pre_norm_wav = mixed_wav

        # Passa 1: medição para loudnorm linear 2-pass (-14 LUFS / -1 dBTP)
        pass1 = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-v", "info",
                "-i", str(pre_norm_wav),
                "-af", f"loudnorm=I={target_lufs:.1f}:TP={target_tp:.1f}:LRA=7:print_format=json",
                "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
        )
        stats = _parse_loudnorm_json(pass1.stderr or "")
        if stats and all(k in stats for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")):
            ln_filter = (
                f"loudnorm=I={target_lufs:.1f}:TP={target_tp:.1f}:LRA=7:"
                f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
                f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
                f"offset={stats['target_offset']}:linear=true"
            )
        else:
            ln_filter = f"loudnorm=I={target_lufs:.1f}:TP={target_tp:.1f}:LRA=7"

        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y", "-i", str(pre_norm_wav),
                # loudnorm linear não garante o true peak e o AAC ainda sobe os picos entre amostras:
                # limitador de segurança em -2 dBFS (≈ -1,3 dBTP depois do AAC), só nos picos.
                "-af", f"{ln_filter},alimiter=limit=0.794:attack=1:release=50:level=0",
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s24le", str(out),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=45,
        )
    return {
        "master_audio": str(out),
        "loudnorm_stats": stats,
        "duration_seconds": timeline_map["total_duration_seconds"],
    }


def mux_master_audio(
    rendered_video: Path | str,
    master_wav: Path | str,
    final_output: Path | str,
    *,
    video_crf_copy: bool = True,
    color_flags: list[str] | None = None,
) -> Path:
    """Combina vídeo renderizado sem re-encodar (ou aplicando tags de cor) com o stem master AAC."""
    vid = Path(rendered_video).resolve()
    aud = Path(master_wav).resolve()
    dst = Path(final_output).resolve()
    temp_dst = dst.with_suffix(".mux.tmp.mp4")

    cmd = [
        "ffmpeg", "-v", "error", "-y",
        "-i", str(vid), "-i", str(aud),
        "-map", "0:v:0", "-map", "1:a:0",
    ]
    if video_crf_copy:
        cmd.extend(["-c:v", "copy"])
        if color_flags and "bt709" in color_flags:
            cmd.extend([
                "-bsf:v",
                "h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1:video_full_range_flag=0",
            ])
    else:
        cmd.extend(["-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p"])
    if color_flags:
        cmd.extend(color_flags)
    # Sem -shortest: com -c:v copy ele corta o vídeo no buffer de intercalação e perde os últimos frames
    # (ffmpeg 9: 2-4 frames, reprovando o QC de sincronia). O corte é pela duração do próprio vídeo.
    vdur = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration", "-of", "csv=p=0", str(vid)],
        capture_output=True, text=True, timeout=15,
    ).stdout.strip().split(",")[0].strip()
    limit = ["-t", f"{float(vdur):.6f}"] if vdur and vdur != "N/A" else ["-shortest"]
    cmd.extend(["-c:a", "aac", "-b:a", "192k", *limit, "-movflags", "+faststart", str(temp_dst)])
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)
    temp_dst.replace(dst)
    return dst


# ---------------------------------------------------------------------------
# A4 · Controle de Qualidade Numérico (blackdetect, silencedetect, LUFS/dBTP, emendas)
# ---------------------------------------------------------------------------

def detect_black_frames(
    video_path: Path | str,
    *,
    min_duration: float = 0.10,
    pix_threshold: float = 0.10,
) -> list[dict[str, float]]:
    res = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-v", "info",
            "-i", str(video_path),
            "-vf", f"blackdetect=d={min_duration:.2f}:pix_th={pix_threshold:.2f}",
            "-an", "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    blacks: list[dict[str, float]] = []
    for line in (res.stderr or "").splitlines():
        m = re.search(
            r"black_start:\s*([-0-9.]+)\s+black_end:\s*([-0-9.]+)\s+black_duration:\s*([-0-9.]+)",
            line,
        )
        if m:
            blacks.append({
                "start": round(float(m.group(1)), 3),
                "end": round(float(m.group(2)), 3),
                "duration": round(float(m.group(3)), 3),
            })
    return blacks


def measure_loudness_ebur128(media_path: Path | str) -> dict[str, float]:
    res = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-v", "info",
            "-i", str(media_path),
            "-af", "ebur128=peak=true", "-vn", "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    stderr = res.stderr or ""
    integrated_matches = re.findall(r"^\s*I:\s*([-0-9.]+)\s*LUFS", stderr, re.M)
    lra_matches = re.findall(r"^\s*LRA:\s*([-0-9.]+)\s*LU", stderr, re.M)
    peak_matches = re.findall(r"^\s*Peak:\s*([-0-9.]+)\s*dBFS", stderr, re.M)
    return {
        "integrated_lufs": float(integrated_matches[-1]) if integrated_matches else -70.0,
        "lra_lu": float(lra_matches[-1]) if lra_matches else 0.0,
        "true_peak_dbtp": float(peak_matches[-1]) if peak_matches else -70.0,
    }


def measure_splice_peaks(
    media_path: Path | str,
    splice_times: list[float],
    *,
    half_window: float = 0.08,
    max_splice_peak_dbfs: float = -0.5,
) -> list[dict[str, Any]]:
    alerts: list[dict[str, Any]] = []
    for t in splice_times:
        st = max(0.0, t - half_window)
        vol = measure_audio_interval(media_path, st, st + half_window * 2)
        if vol["max_volume_db"] > max_splice_peak_dbfs:
            alerts.append({
                "time": round(t, 3),
                "peak_dbfs": round(vol["max_volume_db"], 2),
                "threshold_dbfs": max_splice_peak_dbfs,
            })
    return alerts


def run_numeric_qc(
    video_path: Path | str,
    *,
    expected_duration: float,
    expected_width: int = 1080,
    expected_height: int = 1920,
    target_lufs: float = -14.0,
    lufs_tolerance: float = 1.0,
    max_true_peak_dbtp: float = -1.0,
    splice_times: list[float] | None = None,
    reference_audio_media: Path | str | None = None,
    reference_audio_offset_seconds: float = 0.0,
    reference_video_frame_media: Path | str | None = None,
    require_bt709_tv: bool = False,
) -> dict[str, Any]:
    """QC numérico completo para entrega social: formato, sincronismo, EBU R128, picos em emendas, blackdetect e pausas."""
    v_path = Path(video_path)
    probe_out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(v_path)],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    pdata = json.loads(probe_out.stdout)
    vs = next((s for s in pdata["streams"] if s["codec_type"] == "video"), {})
    as_ = next((s for s in pdata["streams"] if s["codec_type"] == "audio"), {})
    actual_dur = float(pdata["format"]["duration"])

    blockers: list[str] = []
    if (vs.get("width"), vs.get("height")) != (expected_width, expected_height):
        blockers.append(f"Resolução divergente: {vs.get('width')}x{vs.get('height')} != {expected_width}x{expected_height}")
    if vs.get("codec_name") != "h264" or as_.get("codec_name") != "aac":
        blockers.append(f"Codec inválido: {vs.get('codec_name')}/{as_.get('codec_name')} (esperado h264/aac)")
    if vs.get("avg_frame_rate") != "30/1":
        blockers.append(f"Frame rate {vs.get('avg_frame_rate')} difere de 30/1 CFR.")
    if abs(actual_dur - expected_duration) > 0.15:
        blockers.append(f"Duração {actual_dur:.3f}s difere de {expected_duration:.3f}s.")

    loudness = measure_loudness_ebur128(v_path)
    lufs_ok = abs(loudness["integrated_lufs"] - target_lufs) <= lufs_tolerance
    tp_ok = loudness["true_peak_dbtp"] <= max_true_peak_dbtp + 0.05
    if not lufs_ok:
        blockers.append(
            f"Loudness integrado {loudness['integrated_lufs']:.2f} LUFS fora de {target_lufs:.1f}±{lufs_tolerance:.1f} LU."
        )
    if not tp_ok:
        blockers.append(
            f"True peak {loudness['true_peak_dbtp']:.2f} dBTP excede limite de {max_true_peak_dbtp:.1f} dBTP."
        )

    splice_alerts = measure_splice_peaks(v_path, splice_times or [])
    if splice_alerts:
        blockers.append(f"Picos acima do limite detectados nas emendas: {splice_alerts}")

    sync_report: dict[str, Any] | None = None
    if reference_audio_media and Path(reference_audio_media).is_file():
        sync_report = measure_av_sync(
            reference_audio_media,
            v_path,
            actual_dur,
            reference_offset_seconds=reference_audio_offset_seconds,
        )
        if not sync_report["passed"]:
            blockers.append(f"Dessincronia A/V excede limite: {sync_report['max_abs_drift_ms']} ms")

    color_report: dict[str, Any] | None = None
    if require_bt709_tv:
        color_report = verify_sdr_color_output(
            v_path,
            reference_video=reference_video_frame_media,
            sample_seconds=min(max(0.5, actual_dur * 0.5), max(0.5, actual_dur - 0.5)),
        )
        if not color_report["passed"]:
            blockers.append("Falha na verificação de perfil SDR bt709/tv ou quadro visual diverge da prévia.")

    blacks = detect_black_frames(v_path)
    silences = detect_silences(v_path, 0.0, actual_dur, noise_db=-45.0, min_duration=0.60)
    editorial_occurrences: list[dict[str, Any]] = [
        {"type": "black_frame", **b} for b in blacks
    ] + [
        {"type": "long_silence", **s} for s in silences
    ]

    return {
        "passed": len(blockers) == 0,
        "blockers": blockers,
        "duration": round(actual_dur, 3),
        "width": vs.get("width"),
        "height": vs.get("height"),
        "loudness": loudness,
        "splice_alerts": splice_alerts,
        "sync": sync_report,
        "color": color_report,
        "editorial_occurrences": editorial_occurrences,
    }
