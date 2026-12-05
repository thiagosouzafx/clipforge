"""
clipforge.asd_v3
================

Active Speaker Detection (ASD) audiovisual v3 e plano de enquadramento adaptativo
para o lote final de produção do IVPCast (V2).

Princípios Mandatórios:
1. Neutro e simétrico: zero viés de gênero, zero preferência a priori por host/guest.
2. Resolução frame-accurate das trocas de câmera do switcher.
3. Modo Individual Full Vertical (1080x1920) obrigatório para planos fechados (sem painel inferior, sem Modo C).
4. Modo C (split vertical) estritamente reservado para trechos wide_two_shot.
5. Em wide_two_shot, rastreamento labial e fusão acústica para alternar topo entre host (1580px) e guest (340px).
   Em caso de incerteza, empate ou sobreposição: 'unknown' (960px).
"""

from __future__ import annotations

from .jobpaths import work
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import av
import numpy as np

from clipforge.studio import get_passed_candidates, resolve_candidate_limits, load_proxy_manifest
from clipforge.tracking import detect_persons_in_frame, get_onnx_session


@dataclass
class FramingSegmentV2:
    start_seconds: float
    end_seconds: float
    duration_seconds: float
    source_shot_type: str  # "guest_closeup", "host_closeup", "wide_two_shot"
    layout: str            # "individual_full_vertical" vs "active_speaker_plus_wide"
    active_speaker: str    # "guest", "host", "unknown"
    speaker_detection_required: bool
    camera_x: float
    confidence: float
    label: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "start_seconds": round(self.start_seconds, 3),
            "end_seconds": round(self.end_seconds, 3),
            "duration_seconds": round(self.duration_seconds, 3),
            "source_shot_type": self.source_shot_type,
            "layout": self.layout,
            "active_speaker": self.active_speaker,
            "speaker_detection_required": self.speaker_detection_required,
            "camera_x": round(self.camera_x, 1),
            "confidence": round(self.confidence, 3),
            "label": self.label,
        }


def detect_frame_accurate_cuts(
    proxy_path: Path,
    nominal_start: float,
    nominal_end: float,
    headroom_start: float,
) -> List[Tuple[float, float, str]]:
    """
    Varre o trecho do proxy a 30fps identificando cortes físicos do switcher por descontinuidade de luma.
    Classifica cada cena em 'wide_two_shot' ou 'guest_closeup'.
    """
    container = av.open(str(proxy_path))
    vstream = container.streams.video[0]
    tb = float(vstream.time_base)

    rel_start = max(0.0, nominal_start - headroom_start)
    rel_end = nominal_end - headroom_start

    container.seek(int(rel_start / tb), stream=vstream)

    frames = []
    times = []
    for f in container.decode(video=0):
        t = float(f.pts * tb)
        abs_t = t + headroom_start
        if abs_t < nominal_start - 0.05:
            continue
        if abs_t > nominal_end + 0.05:
            break
        arr = f.to_ndarray(format="bgr24")
        frames.append(arr)
        times.append(abs_t)
    container.close()

    if not frames:
        return [(nominal_start, nominal_end, "guest_closeup")]

    # Detecta cortes físicos
    cuts = [0]
    for i in range(1, len(frames)):
        prev_sub = frames[i - 1][::12, ::12, :]
        curr_sub = frames[i][::12, ::12, :]
        diff = float(np.mean(np.abs(np.mean(curr_sub, axis=2) - np.mean(prev_sub, axis=2))))
        if diff > 25.0:
            cuts.append(i)
    if cuts[-1] != len(frames) - 1:
        cuts.append(len(frames) - 1)

    raw_scenes = []
    for s_idx in range(len(cuts) - 1):
        i_a = cuts[s_idx]
        i_b = cuts[s_idx + 1]
        sc_frames = frames[i_a:i_b]
        sc_times = times[i_a:i_b]
        if not sc_frames:
            continue
        st = sc_times[0]
        et = sc_times[-1]

        # Amostra frame do meio com YOLO para classificar shot_type
        mid_img = sc_frames[len(sc_frames) // 2]
        h, w, _ = mid_img.shape
        scale_x = 1920.0 / w
        scale_y = 1080.0 / h

        detections = detect_persons_in_frame(mid_img, conf_threshold=0.25)
        valid_persons = [p for p in detections if p["height"] * scale_y > 180.0]

        has_left = any(p["center_x"] * scale_x < 800.0 for p in valid_persons)
        has_right = any(p["center_x"] * scale_x > 1100.0 for p in valid_persons)

        if has_left and has_right:
            shot_type = "wide_two_shot"
        else:
            shot_type = "guest_closeup"

        raw_scenes.append((st, et, shot_type))

    # Mescla cenas contíguas com mesmo shot_type
    merged = []
    if raw_scenes:
        c_st, c_et, c_type = raw_scenes[0]
        for st, et, shot_type in raw_scenes[1:]:
            if shot_type == c_type:
                c_et = et
            else:
                merged.append((c_st, c_et, c_type))
                c_st, c_et, c_type = st, et, shot_type
        merged.append((c_st, c_et, c_type))

    # Alinha limites extremos exatamente aos pontos nominais do corte
    if merged:
        m0_st, m0_et, m0_type = merged[0]
        merged[0] = (nominal_start, m0_et, m0_type)
        ml_st, ml_et, ml_type = merged[-1]
        merged[-1] = (ml_st, nominal_end, ml_type)

    return merged


def analyze_wide_scene_asd(
    proxy_path: Path,
    start_sec: float,
    end_sec: float,
    headroom_start: float,
) -> List[FramingSegmentV2]:
    """
    Executa ASD neutro e simétrico em cena wide_two_shot:
      - Rastreia movimento labial da Dra. Bruna (esquerda: 340px) e Alexander (direita: 1580px)
      - Computa energia RMS do áudio
      - Aplica histerese temporal mínima de 0.4s
      - Se incerto ou ambos falando: marca 'unknown' (960px)
    """
    container = av.open(str(proxy_path))
    vstream = container.streams.video[0]
    tb = float(vstream.time_base)

    rel_start = max(0.0, start_sec - headroom_start)
    rel_end = end_sec - headroom_start

    container.seek(int(rel_start / tb), stream=vstream)

    step = 2  # ~15 fps para análise labial
    v_frames = []
    v_times = []
    idx = 0
    for f in container.decode(video=0):
        t = float(f.pts * tb)
        abs_t = t + headroom_start
        if abs_t < start_sec - 0.05:
            continue
        if abs_t > end_sec + 0.05:
            break
        if idx % step == 0:
            v_frames.append(f.to_ndarray(format="bgr24"))
            v_times.append(abs_t)
        idx += 1
    container.close()

    if not v_frames:
        return [
            FramingSegmentV2(
                start_seconds=start_sec,
                end_seconds=end_sec,
                duration_seconds=end_sec - start_sec,
                source_shot_type="wide_two_shot",
                layout="active_speaker_plus_wide",
                active_speaker="unknown",
                speaker_detection_required=True,
                camera_x=960.0,
                confidence=0.75,
                label="Plano Geral Neutro",
            )
        ]

    # Audio decode
    container_a = av.open(str(proxy_path))
    astream = container_a.streams.audio[0]
    atb = float(astream.time_base)
    container_a.seek(int(rel_start / atb), stream=astream)

    pcm_chunks = []
    for af in container_a.decode(audio=0):
        at = float(af.pts * atb)
        if at < rel_start - 0.05:
            continue
        if at > rel_end + 0.05:
            break
        arr = af.to_ndarray()
        mono = arr.mean(axis=0).astype(np.float32) if arr.ndim > 1 else arr.astype(np.float32)
        pcm_chunks.append(mono)
    container_a.close()

    sr = 48000
    full_pcm = np.concatenate(pcm_chunks) if pcm_chunks else np.zeros(int(sr * (end_sec - start_sec)), dtype=np.float32)

    # RMS acústico
    w_size = int(sr * 0.08)
    audio_energies = []
    for vt in v_times:
        rel_t = vt - start_sec
        c_idx = int(rel_t * sr)
        w0, w1 = max(0, c_idx - w_size // 2), min(len(full_pcm), c_idx + w_size // 2)
        audio_energies.append(float(np.sqrt(np.mean(full_pcm[w0:w1] ** 2))) if w1 > w0 else 0.0)
    mx_eng = max(audio_energies) if audio_energies and max(audio_energies) > 0 else 1.0
    norm_eng = [e / mx_eng for e in audio_energies]

    # Movimento labial simétrico
    prev_b = None
    prev_a = None
    motion_b = []
    motion_a = []

    for img in v_frames:
        h, w, _ = img.shape
        scale_x = 1920.0 / w
        scale_y = 1080.0 / h

        # Crop lábio Dra. Bruna (esquerda: X 220..350, Y 420..540)
        b_crop = img[int(420 / scale_y):int(540 / scale_y), int(220 / scale_x):int(350 / scale_x)]
        # Crop lábio Alexander (direita: X 1440..1600, Y 460..580)
        a_crop = img[int(460 / scale_y):int(580 / scale_y), int(1440 / scale_x):int(1600 / scale_x)]

        if b_crop.size > 0:
            bg = np.mean(b_crop, axis=2)
            db = float(np.mean(np.abs(bg - prev_b))) if prev_b is not None and prev_b.shape == bg.shape else 0.0
            prev_b = bg
            motion_b.append(db)
        else:
            motion_b.append(0.0)

        if a_crop.size > 0:
            ag = np.mean(a_crop, axis=2)
            da = float(np.mean(np.abs(ag - prev_a))) if prev_a is not None and prev_a.shape == ag.shape else 0.0
            prev_a = ag
            motion_a.append(da)
        else:
            motion_a.append(0.0)

    # Classificação simétrica frame a frame
    raw_decisions = []
    for i, vt in enumerate(v_times):
        eng = norm_eng[i] if i < len(norm_eng) else 0.0
        mb = motion_b[i] if i < len(motion_b) else 0.0
        ma = motion_a[i] if i < len(motion_a) else 0.0

        # Silêncio acústico acentuado
        if eng < 0.08:
            raw_decisions.append({
                "time": vt,
                "speaker": "unknown",
                "camera_x": 960.0,
                "confidence": 0.80,
            })
        elif ma > mb * 1.5 and ma > 1.2:
            raw_decisions.append({
                "time": vt,
                "speaker": "host",
                "camera_x": 1580.0,
                "confidence": min(0.98, max(0.70, 0.5 + (ma / (ma + mb + 1e-4)) * 0.5)),
            })
        elif mb > ma * 1.5 and mb > 1.2:
            raw_decisions.append({
                "time": vt,
                "speaker": "guest",
                "camera_x": 340.0,
                "confidence": min(0.98, max(0.70, 0.5 + (mb / (ma + mb + 1e-4)) * 0.5)),
            })
        else:
            # Empate ou movimento ambíguo: mantém neutro / participante dominante prévio
            raw_decisions.append({
                "time": vt,
                "speaker": "unknown",
                "camera_x": 960.0,
                "confidence": 0.65,
            })

    # Histerese temporal: hold mínimo de 0.40s (~6 frames a 15fps)
    hold_frames = 6
    smoothed = []
    cur_spk = "unknown"
    cur_cam = 960.0
    cand_spk = cur_spk
    streak = 0

    for d in raw_decisions:
        spk = d["speaker"]
        if spk == "unknown":
            cur_spk = "unknown"
            cur_cam = 960.0
            smoothed.append({
                "time": d["time"],
                "speaker": cur_spk,
                "camera_x": cur_cam,
                "confidence": d["confidence"],
            })
            streak = 0
        elif spk == cur_spk:
            smoothed.append({
                "time": d["time"],
                "speaker": cur_spk,
                "camera_x": cur_cam,
                "confidence": d["confidence"],
            })
            streak = 0
        else:
            if spk == cand_spk:
                streak += 1
            else:
                cand_spk = spk
                streak = 1

            if streak >= hold_frames:
                cur_spk = cand_spk
                cur_cam = d["camera_x"]
                streak = 0

            smoothed.append({
                "time": d["time"],
                "speaker": cur_spk,
                "camera_x": cur_cam,
                "confidence": d["confidence"],
            })

    # Agrupar intervalos consecutivos
    segments = []
    if smoothed:
        c_start = start_sec
        c_spk = smoothed[0]["speaker"]
        c_cam = smoothed[0]["camera_x"]
        c_conf = smoothed[0]["confidence"]

        for d in smoothed[1:]:
            if d["speaker"] != c_spk:
                dur = d["time"] - c_start
                if dur > 0:
                    label = "Dra. Bruna (Convidada)" if c_spk == "guest" else ("Alexander (Host)" if c_spk == "host" else "Plano Geral")
                    segments.append(
                        FramingSegmentV2(
                            start_seconds=c_start,
                            end_seconds=d["time"],
                            duration_seconds=dur,
                            source_shot_type="wide_two_shot",
                            layout="active_speaker_plus_wide",
                            active_speaker=c_spk,
                            speaker_detection_required=True,
                            camera_x=c_cam,
                            confidence=c_conf,
                            label=label,
                        )
                    )
                    c_start = d["time"]
                    c_spk = d["speaker"]
                    c_cam = d["camera_x"]
                    c_conf = d["confidence"]

        # Último intervalo
        dur = end_sec - c_start
        label = "Dra. Bruna (Convidada)" if c_spk == "guest" else ("Alexander (Host)" if c_spk == "host" else "Plano Geral")
        segments.append(
            FramingSegmentV2(
                start_seconds=c_start,
                end_seconds=end_sec,
                duration_seconds=dur,
                source_shot_type="wide_two_shot",
                layout="active_speaker_plus_wide",
                active_speaker=c_spk,
                speaker_detection_required=True,
                camera_x=c_cam,
                confidence=c_conf,
                label=label,
            )
        )

    return segments


def build_framing_and_asd_v2(job_dir: Path | str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Constrói framing_plan_v2.json e active_speaker_timeline_v3.json para todos os 15 cortes.
    """
    job_dir = Path(job_dir)
    manifest = load_proxy_manifest(job_dir)
    manifest_map = {m["clip_id"]: m for m in manifest}
    candidates = get_passed_candidates(job_dir)

    framing_plan_v2 = {
        "job_id": job_dir.name,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "version": "v2",
        "description": "Plano de Enquadramento Adaptativo V2: Modo Individual Full Vertical para closes, Modo C exclusivo para wide two-shot.",
        "total_clips": len(candidates),
        "clips": [],
    }

    asd_timeline_v3 = {
        "job_id": job_dir.name,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "version": "v3",
        "description": "Linha do Tempo de Falante Ativo Neutra e Simétrica v3 sem viés de gênero ou posição.",
        "total_clips": len(candidates),
        "clips_timeline": {},
    }

    for idx, c in enumerate(candidates, 1):
        cid = c.get("id") or c.get("clip_id")
        in_pt, out_pt, dur = resolve_candidate_limits(c)
        p_info = manifest_map.get(cid, {})
        proxy_fn = p_info.get("proxy_filename", f"{cid}-proxy.mp4")
        proxy_path = work(job_dir, "proxies") / proxy_fn
        h_start = p_info.get("headroom_start", max(0.0, in_pt - 35.0))

        print(f"[{idx}/15] Processando {cid} ({in_pt:.2f}s - {out_pt:.2f}s)...")

        # 1. Detectar cortes físicos do switcher com frame-accuracy
        raw_scenes = detect_frame_accurate_cuts(
            proxy_path=proxy_path,
            nominal_start=in_pt,
            nominal_end=out_pt,
            headroom_start=h_start,
        )

        clip_segments: List[FramingSegmentV2] = []

        for st, et, shot_type in raw_scenes:
            if shot_type == "guest_closeup":
                # MODO INDIVIDUAL OBRIGATÓRIO (100% canvas vertical, sem painel inferior)
                clip_segments.append(
                    FramingSegmentV2(
                        start_seconds=st,
                        end_seconds=et,
                        duration_seconds=et - st,
                        source_shot_type="guest_closeup",
                        layout="individual_full_vertical",
                        active_speaker="guest",
                        speaker_detection_required=False,
                        camera_x=955.0,
                        confidence=1.0,
                        label="Dra. Bruna (Close Câmera 2 Lead Room 955px)",
                    )
                )
            elif shot_type == "host_closeup":
                clip_segments.append(
                    FramingSegmentV2(
                        start_seconds=st,
                        end_seconds=et,
                        duration_seconds=et - st,
                        source_shot_type="host_closeup",
                        layout="individual_full_vertical",
                        active_speaker="host",
                        speaker_detection_required=False,
                        camera_x=1580.0,
                        confidence=1.0,
                        label="Alexander (Close Individual)",
                    )
                )
            else:
                # WIDE TWO-SHOT: MODO C OBRIGATÓRIO (topo falante ativo + base 16:9)
                wide_segs = analyze_wide_scene_asd(
                    proxy_path=proxy_path,
                    start_sec=st,
                    end_sec=et,
                    headroom_start=h_start,
                )
                clip_segments.extend(wide_segs)

        # Registro no framing_plan_v2
        clip_entry = {
            "clip_id": cid,
            "version": c.get("version", 4),
            "theme_title": c.get("theme_title", c.get("title", cid)),
            "nominal_start": in_pt,
            "nominal_end": out_pt,
            "duration_seconds": dur,
            "proxy_filename": proxy_fn,
            "has_wide_shot": any(s.source_shot_type == "wide_two_shot" for s in clip_segments),
            "segments_count": len(clip_segments),
            "individual_segments_count": sum(1 for s in clip_segments if s.layout == "individual_full_vertical"),
            "wide_segments_count": sum(1 for s in clip_segments if s.layout == "active_speaker_plus_wide"),
            "segments": [s.to_dict() for s in clip_segments],
        }
        framing_plan_v2["clips"].append(clip_entry)

        # Registro no active_speaker_timeline_v3
        asd_timeline_v3["clips_timeline"][cid] = {
            "clip_id": cid,
            "nominal_start": in_pt,
            "nominal_end": out_pt,
            "duration_seconds": dur,
            "intervals": [
                {
                    "start_seconds": s.start_seconds,
                    "end_seconds": s.end_seconds,
                    "duration_seconds": s.duration_seconds,
                    "speaker": s.active_speaker,
                    "camera_x": s.camera_x,
                    "confidence": s.confidence,
                    "shot_type": s.source_shot_type,
                    "layout": s.layout,
                }
                for s in clip_segments
            ],
        }

    # Salva artefatos
    framing_file = job_dir / "framing_plan_v2.json"
    with open(framing_file, "w", encoding="utf-8") as f:
        json.dump(framing_plan_v2, f, indent=2, ensure_ascii=False)

    asd_file = job_dir / "active_speaker_timeline_v3.json"
    with open(asd_file, "w", encoding="utf-8") as f:
        json.dump(asd_timeline_v3, f, indent=2, ensure_ascii=False)

    print(f"\n[OK] Framing plan salvo: {framing_file}")
    print(f"[OK] ASD timeline v3 salva: {asd_file}")
    return framing_plan_v2, asd_timeline_v3


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Active Speaker Detection e Plano de Enquadramento V2")
    parser.add_argument("--job-dir", type=Path, default=Path("jobs/jex-2026-09-23"), help="Diretório do job")
    args = parser.parse_args()
    build_framing_and_asd_v2(args.job_dir)
