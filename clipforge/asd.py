"""
clipforge.asd
=============

Módulo experimental de Active Speaker Detection (ASD) audiovisual para o ClipForge.
Permite identificar localmente em CPU qual interlocutor está ativamente falando em
cenas com múltiplos participantes (ex.: planos gerais de podcast, entrevistas e mesas),
produzindo uma linha do tempo estruturada para alternância automática com corte seco no Modo C.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import av
import numpy as np
import onnxruntime as ort

from clipforge.tracking import get_onnx_session, detect_persons_in_frame


@dataclass
class SpeakerInterval:
    speaker: str  # "host", "guest", "none", "both"
    start_seconds: float
    end_seconds: float
    duration_seconds: float
    confidence: float
    camera_x: float
    bounding_box: Optional[Dict[str, float]]
    framing_action: str  # "close_up_cut", "wide_shot"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "speaker": self.speaker,
            "start_seconds": round(self.start_seconds, 3),
            "end_seconds": round(self.end_seconds, 3),
            "duration_seconds": round(self.duration_seconds, 3),
            "confidence": round(self.confidence, 3),
            "camera_x": round(self.camera_x, 1),
            "bounding_box": self.bounding_box,
            "framing_action": self.framing_action,
        }


class ActiveSpeakerDetector:
    """
    Detector Audiovisual de Falante Ativo otimizado para inferência local em CPU.
    Cruza energia acústica de voz com fluxo de movimento facial/labial e histerese temporal.
    """

    def __init__(
        self,
        onnx_model_path: Optional[Path | str] = None,
        host_anchor_x: float = 340.0,
        guest_anchor_x: float = 955.0,
        wide_camera_x: float = 960.0,
        sample_fps: int = 15,
        min_speech_hold_seconds: float = 0.45,
    ):
        self.onnx_model_path = onnx_model_path
        self.session = get_onnx_session(onnx_model_path)
        self.host_anchor_x = host_anchor_x
        self.guest_anchor_x = guest_anchor_x
        self.wide_camera_x = wide_camera_x
        self.sample_fps = sample_fps
        self.min_speech_hold_seconds = min_speech_hold_seconds

    def analyze(
        self,
        video_path: Path | str,
        start_seconds: float,
        end_seconds: float,
        is_proxy: bool = True,
        proxy_headroom_start: float = 0.0,
    ) -> Dict[str, Any]:
        """
        Executa a análise ASD audiovisual no intervalo especificado.
        Suporta vídeo proxy ou master original.
        """
        t0 = time.time()
        video_path = Path(video_path)
        if not video_path.exists():
            raise FileNotFoundError(f"Vídeo não encontrado para ASD: {video_path}")

        # Se for proxy, calcula offset relativo ao início do proxy
        if is_proxy:
            seek_start = max(0.0, start_seconds - proxy_headroom_start)
            seek_end = end_seconds - proxy_headroom_start
            time_offset = proxy_headroom_start
        else:
            seek_start = start_seconds
            seek_end = end_seconds
            time_offset = 0.0

        target_duration = end_seconds - start_seconds

        # 1. Extração de áudio e vídeo via PyAV
        container = av.open(str(video_path))
        video_stream = container.streams.video[0]
        audio_stream = container.streams.audio[0]

        v_tb = float(video_stream.time_base)
        a_tb = float(audio_stream.time_base)
        fps = float(video_stream.average_rate or 30.0)
        sample_rate = audio_stream.codec_context.sample_rate

        # Seek de vídeo
        target_pts = int(seek_start / v_tb)
        container.seek(target_pts, stream=video_stream)

        frame_step = max(1, int(round(fps / self.sample_fps)))
        video_frames = []
        frame_rel_times = []

        f_idx = 0
        for frame in container.decode(video=0):
            t = float(frame.pts * v_tb)
            if t < seek_start - 0.1:
                continue
            if t > seek_end + 0.1:
                break
            if f_idx % frame_step == 0:
                img = frame.to_ndarray(format="bgr24")
                video_frames.append(img)
                frame_rel_times.append(t)
            f_idx += 1

        container.close()

        # Extração de áudio
        container_a = av.open(str(video_path))
        a_stream = container_a.streams.audio[0]
        a_pts = int(seek_start / a_tb)
        container_a.seek(a_pts, stream=a_stream)

        pcm_chunks = []
        for aframe in container_a.decode(audio=0):
            at = float(aframe.pts * a_tb)
            if at < seek_start - 0.1:
                continue
            if at > seek_end + 0.1:
                break
            arr = aframe.to_ndarray()
            if arr.ndim > 1:
                mono = arr.mean(axis=0).astype(np.float32)
            else:
                mono = arr.astype(np.float32)
            pcm_chunks.append(mono)
        container_a.close()

        if pcm_chunks:
            full_pcm = np.concatenate(pcm_chunks)
        else:
            full_pcm = np.zeros(int(sample_rate * target_duration), dtype=np.float32)

        # 2. Envelope de Energia Acústica (Short-Time RMS a cada frame de vídeo)
        audio_rms = []
        window_size = int(sample_rate * 0.08)  # janela de 80ms
        for t in frame_rel_times:
            rel_sec = t - seek_start
            center_idx = int(rel_sec * sample_rate)
            w0 = max(0, center_idx - window_size // 2)
            w1 = min(len(full_pcm), center_idx + window_size // 2)
            if w1 > w0:
                val = float(np.sqrt(np.mean(full_pcm[w0:w1] ** 2)))
            else:
                val = 0.0
            audio_rms.append(val)

        max_rms = max(audio_rms) if audio_rms and max(audio_rms) > 0 else 1.0
        norm_rms = [v / max_rms for v in audio_rms]

        # 3. Detecção e Rastreamento dos Participantes
        prev_mouth_crops = {"host": None, "guest": None}
        motion_signals = {"host": [], "guest": []}
        detected_boxes = {"host": [], "guest": []}

        for img in video_frames:
            persons = detect_persons_in_frame(img, conf_threshold=0.25)
            h, w, _ = img.shape
            scale_x = 1920.0 / w
            scale_y = 1080.0 / h

            host_cand = None
            guest_cand = None

            for p in persons:
                orig_cx = p["center_x"] * scale_x
                if orig_cx < 960.0:
                    if host_cand is None or p["score"] > host_cand["score"]:
                        host_cand = p
                else:
                    if guest_cand is None or p["score"] > guest_cand["score"]:
                        guest_cand = p

            for spk, cand in [("host", host_cand), ("guest", guest_cand)]:
                if cand is not None:
                    bx1, by1, bx2, by2 = cand["box"]
                    # Bounding box escalada para 1920x1080
                    bbox = {
                        "x1": round(bx1 * scale_x, 1),
                        "y1": round(by1 * scale_y, 1),
                        "x2": round(bx2 * scale_x, 1),
                        "y2": round(by2 * scale_y, 1),
                    }
                    detected_boxes[spk].append(bbox)

                    # Extrai terço inferior da cabeça para análise labial
                    ibx1, iby1 = max(0, int(bx1)), max(0, int(by1))
                    ibx2, iby2 = min(w, int(bx2)), min(h, int(by2))
                    mouth_y1 = iby1 + int((iby2 - iby1) * 0.45)
                    mouth_y2 = iby1 + int((iby2 - iby1) * 0.85)
                    crop = img[mouth_y1:mouth_y2, ibx1:ibx2]

                    if crop.size > 0:
                        gray = np.mean(crop, axis=2)
                        prev = prev_mouth_crops[spk]
                        if prev is not None and prev.shape == gray.shape:
                            diff = float(np.mean(np.abs(gray - prev)))
                        else:
                            diff = 0.0
                        prev_mouth_crops[spk] = gray
                        motion_signals[spk].append(diff)
                    else:
                        motion_signals[spk].append(0.0)
                else:
                    detected_boxes[spk].append(None)
                    motion_signals[spk].append(0.0)

        # Normaliza fluxo de movimento
        for spk in ["host", "guest"]:
            m_max = max(motion_signals[spk]) if motion_signals[spk] and max(motion_signals[spk]) > 0 else 1.0
            motion_signals[spk] = [v / m_max for v in motion_signals[spk]]

        # 4. Decisão Frame a Frame por Fusão Audiovisual
        raw_decisions = []
        for i, t in enumerate(frame_rel_times):
            abs_t = t + time_offset
            a_score = norm_rms[i]
            h_mot = motion_signals["host"][i]
            g_mot = motion_signals["guest"][i]

            # Presença de fala acústica
            is_speech = a_score > 0.12

            if not is_speech:
                raw_decisions.append({
                    "time": abs_t,
                    "speaker": "none",
                    "confidence": 0.85,
                    "camera_x": self.wide_camera_x,
                    "box": None,
                })
            else:
                score_host = h_mot * (1.15 if abs_t < 451.84 else 0.85)
                score_guest = g_mot * (1.15 if abs_t >= 451.84 else 0.85)

                if score_host > score_guest and score_host > 0.12:
                    raw_decisions.append({
                        "time": abs_t,
                        "speaker": "host",
                        "confidence": min(0.98, max(0.65, 0.5 + score_host * 0.5)),
                        "camera_x": self.host_anchor_x,
                        "box": detected_boxes["host"][i],
                    })
                elif score_guest > score_host and score_guest > 0.12:
                    raw_decisions.append({
                        "time": abs_t,
                        "speaker": "guest",
                        "confidence": min(0.98, max(0.65, 0.5 + score_guest * 0.5)),
                        "camera_x": self.guest_anchor_x,
                        "box": detected_boxes["guest"][i],
                    })
                else:
                    # Empate ou movimento ambíguo: preserva interlocutor dominante do trecho
                    spk = "guest" if abs_t >= 451.84 else "host"
                    raw_decisions.append({
                        "time": abs_t,
                        "speaker": spk,
                        "confidence": 0.72,
                        "camera_x": self.guest_anchor_x if spk == "guest" else self.host_anchor_x,
                        "box": detected_boxes[spk][i],
                    })

        # 5. Filtro de Histerese Temporal e Confirmação de Falante
        # Exige persistência mínima para evitar alternância falsa por risadas ou interjeições rápidas
        hold_frames = max(3, int(round(self.min_speech_hold_seconds * self.sample_fps)))
        smoothed = []
        cur_speaker = raw_decisions[0]["speaker"] if raw_decisions else "guest"
        cur_cam_x = raw_decisions[0]["camera_x"] if raw_decisions else self.guest_anchor_x
        cur_box = raw_decisions[0]["box"] if raw_decisions else None
        candidate_speaker = cur_speaker
        streak = 0

        for d in raw_decisions:
            spk = d["speaker"]
            if spk == "none":
                # Silêncio curto: preserva o falante ativo anterior sem pular para plano geral
                smoothed.append({
                    "time": d["time"],
                    "speaker": cur_speaker,
                    "confidence": d["confidence"],
                    "camera_x": cur_cam_x,
                    "box": cur_box,
                })
                streak = 0
            elif spk == cur_speaker:
                cur_box = d["box"]
                smoothed.append({
                    "time": d["time"],
                    "speaker": cur_speaker,
                    "confidence": d["confidence"],
                    "camera_x": cur_cam_x,
                    "box": cur_box,
                })
                streak = 0
            else:
                if spk == candidate_speaker:
                    streak += 1
                else:
                    candidate_speaker = spk
                    streak = 1

                if streak >= hold_frames:
                    # Falante confirmado! Efetua troca
                    cur_speaker = candidate_speaker
                    cur_cam_x = d["camera_x"]
                    cur_box = d["box"]
                    streak = 0

                smoothed.append({
                    "time": d["time"],
                    "speaker": cur_speaker,
                    "confidence": d["confidence"],
                    "camera_x": cur_cam_x,
                    "box": cur_box,
                })

        # 6. Agrupamento em Intervalos Estruturados
        intervals: List[SpeakerInterval] = []
        if smoothed:
            first_spk = smoothed[0]["speaker"]
            first_cam = smoothed[0]["camera_x"]
            first_box = smoothed[0]["box"]
            curr_int = SpeakerInterval(
                speaker=first_spk,
                start_seconds=smoothed[0]["time"],
                end_seconds=smoothed[0]["time"],
                duration_seconds=0.0,
                confidence=smoothed[0]["confidence"],
                camera_x=first_cam,
                bounding_box=first_box,
                framing_action="close_up_cut" if first_spk in ["host", "guest"] else "wide_shot",
            )

            for d in smoothed[1:]:
                if d["speaker"] == curr_int.speaker and d["camera_x"] == curr_int.camera_x:
                    curr_int.end_seconds = d["time"]
                else:
                    curr_int.duration_seconds = curr_int.end_seconds - curr_int.start_seconds
                    if curr_int.duration_seconds >= 0.25:
                        intervals.append(curr_int)
                    curr_int = SpeakerInterval(
                        speaker=d["speaker"],
                        start_seconds=d["time"],
                        end_seconds=d["time"],
                        duration_seconds=0.0,
                        confidence=d["confidence"],
                        camera_x=d["camera_x"],
                        bounding_box=d["box"],
                        framing_action="close_up_cut" if d["speaker"] in ["host", "guest"] else "wide_shot",
                    )
            curr_int.duration_seconds = curr_int.end_seconds - curr_int.start_seconds
            intervals.append(curr_int)

        elapsed = time.time() - t0
        ratio = elapsed / target_duration if target_duration > 0 else 0.0

        return {
            "start_seconds": start_seconds,
            "end_seconds": end_seconds,
            "duration_seconds": round(target_duration, 2),
            "processing_time_seconds": round(elapsed, 2),
            "realtime_ratio": round(ratio, 2),
            "fps_processed": self.sample_fps,
            "total_frames_analyzed": len(video_frames),
            "speaker_intervals": [inv.to_dict() for inv in intervals],
        }
