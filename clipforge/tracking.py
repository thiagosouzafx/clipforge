"""Módulo de Tracking Cinematográfico e Enquadramento Vertical Inteligente do ClipForge.

Utiliza detecção de pessoas via rede neural convolucional (YOLOv5n ONNX em CPU/GPU)
combinada com rastreamento temporal com continuidade de sujeito (preacher identity),
filtro cinematográfico responsivo com deadzone e amortecimento exponencial controlado,
e barreira de qualidade rigorosa para auto-reframe vertical 9:16.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import json
from pathlib import Path
import subprocess
from typing import Any, Dict, List, Optional, Tuple, Union
import av
import numpy as np
import onnxruntime as ort

from .jobpaths import work


# Dimensões e constantes físicas da composição vertical 9:16 em 1920x1080
FRAME_WIDTH = 1920.0
FRAME_HEIGHT = 1080.0
CANVAS_WIDTH_9_16 = 1080.0
CANVAS_HEIGHT_9_16 = 1920.0

# O corte horizontal visível no frame original de 1920x1080 é 1080 * (9/16) = 607.5 px
VISIBLE_CROP_WIDTH = CANVAS_WIDTH_9_16 * (FRAME_HEIGHT / CANVAS_HEIGHT_9_16)  # 607.5 px
HALF_CROP_WIDTH = VISIBLE_CROP_WIDTH / 2.0  # 303.75 px

# Limites físicos estritos para manter o crop 9:16 dentro da imagem 1920x1080 sem barras pretas
MIN_CAMERA_X = HALF_CROP_WIDTH  # 303.75 px
MAX_CAMERA_X = FRAME_WIDTH - HALF_CROP_WIDTH  # 1616.25 px
DEFAULT_CENTER_X = FRAME_WIDTH / 2.0  # 960.0 px

# Parâmetros Cinematográficos Padronizados do Auto-Reframe
DEADZONE_PX = 25.0  # Tolerância antes de mover a câmera (evita micro-tremores)
SMOOTH_FACTOR = 0.35  # Taxa de acompanhamento responsiva por amostra (a 2 Hz)
MAX_PAN_VELOCITY_PX_SEC = 220.0  # Limite máximo de velocidade do pan (px/s) para evitar chicotadas

# Limiares Genéricos de Detecção
STAGE_Y_MIN = 350.0
STAGE_Y_MAX = 700.0
STAGE_MIN_HEIGHT = 180.0
STAGE_MIN_SCORE = 0.30


class TrackingMode(str, Enum):
    """Modos editoriais de enquadramento para diferentes naturezas de gravação."""
    SINGLE_PRESENTER = "single_presenter"  # Apresentador único: segue a mesma pessoa
    MULTI_SPEAKER = "multi_speaker"        # Múltiplos participantes: podcasts/mesas, alterna entre interlocutores
    MULTICAMERA = "multicamera"            # Multicâmera: reavalia enquadramento imediatamente em cortes de ângulo
    WIDE_CONTEXT = "wide_context"          # Contexto amplo: preserva enquadramento aberto para slides/telas/ambiente


@dataclass
class TrackingProfile:
    """Perfil configurável de enquadramento para desacoplar regras de palco do motor genérico."""
    name: str = "generic_single_presenter"
    mode: TrackingMode = TrackingMode.SINGLE_PRESENTER
    default_center_x: float = DEFAULT_CENTER_X
    deadzone_px: float = DEADZONE_PX
    smooth_factor: float = SMOOTH_FACTOR
    max_pan_speed_px_sec: float = MAX_PAN_VELOCITY_PX_SEC
    min_person_height: float = 160.0
    min_detection_score: float = 0.30
    stage_x_bounds: Tuple[float, float] = (100.0, 1820.0)
    stage_y_max_head: float = 750.0
    forbidden_zones: List[Dict[str, Any]] = field(default_factory=list)
    camera_cut_threshold_px: float = 280.0
    speaker_switch_tolerance_px: float = 200.0
    wide_context_anchor_x: Optional[float] = None


BUILTIN_PROFILES: Dict[str, TrackingProfile] = {
    # 1. Perfil específico do palco do culto (piloto validado)
    "culto_palco_central": TrackingProfile(
        name="culto_palco_central",
        mode=TrackingMode.SINGLE_PRESENTER,
        default_center_x=960.0,
        deadzone_px=35.0,
        smooth_factor=0.30,
        max_pan_speed_px_sec=220.0,
        min_person_height=180.0,
        stage_x_bounds=(300.0, 1650.0),
        stage_y_max_head=680.0,
        forbidden_zones=[
            {
                "x_max": 520.0,
                "y1_min": 490.0,
                "max_height": 460.0,
                "label": "seated_musicians_left",
            }
        ],
        camera_cut_threshold_px=300.0,
    ),
    # 2. Apresentador Único Genérico (palestras, aulas, vlogs)
    "generic_single_presenter": TrackingProfile(
        name="generic_single_presenter",
        mode=TrackingMode.SINGLE_PRESENTER,
        default_center_x=960.0,
        deadzone_px=25.0,
        smooth_factor=0.35,
        max_pan_speed_px_sec=220.0,
        min_person_height=150.0,
        stage_x_bounds=(100.0, 1820.0),
        stage_y_max_head=800.0,
        forbidden_zones=[],
        camera_cut_threshold_px=280.0,
    ),
    # 3. Múltiplos Participantes (podcasts de mesa, entrevistas, debates)
    "multi_speaker": TrackingProfile(
        name="multi_speaker",
        mode=TrackingMode.MULTI_SPEAKER,
        default_center_x=960.0,
        deadzone_px=35.0,
        smooth_factor=0.40,
        max_pan_speed_px_sec=280.0,
        min_person_height=120.0,  # Aceita participantes sentados à mesa
        stage_x_bounds=(50.0, 1870.0),
        stage_y_max_head=850.0,
        forbidden_zones=[],
        speaker_switch_tolerance_px=180.0,
        camera_cut_threshold_px=250.0,
    ),
    # 4. Gravação Multicâmera (cortes de transmissão frequentes)
    "multicamera": TrackingProfile(
        name="multicamera",
        mode=TrackingMode.MULTICAMERA,
        default_center_x=960.0,
        deadzone_px=20.0,
        smooth_factor=0.35,
        max_pan_speed_px_sec=350.0,  # Re-alinhamento ágil em cortes de ângulo
        min_person_height=140.0,
        stage_x_bounds=(80.0, 1840.0),
        stage_y_max_head=800.0,
        camera_cut_threshold_px=220.0,
    ),
    # 5. Contexto Visual Amplo (slides, telas, demonstrações, palco aberto)
    "wide_context": TrackingProfile(
        name="wide_context",
        mode=TrackingMode.WIDE_CONTEXT,
        default_center_x=960.0,
        deadzone_px=120.0,  # Deadzone ampla para manter enquadramento estável e aberto
        smooth_factor=0.15,
        max_pan_speed_px_sec=140.0,
        min_person_height=120.0,
        stage_x_bounds=(0.0, 1920.0),
        stage_y_max_head=900.0,
        wide_context_anchor_x=960.0,
    ),
}


def get_tracking_profile(profile: Optional[Union[TrackingProfile, str, Dict[str, Any]]] = None) -> TrackingProfile:
    """Resolve um perfil de tracking por nome pré-definido, instância ou dicionário."""
    if profile is None:
        return BUILTIN_PROFILES["generic_single_presenter"]
    if isinstance(profile, TrackingProfile):
        return profile
    if isinstance(profile, str):
        if profile in BUILTIN_PROFILES:
            return BUILTIN_PROFILES[profile]
        for p in BUILTIN_PROFILES.values():
            if p.mode.value == profile:
                return p
        raise ValueError(f"Perfil de tracking desconhecido: '{profile}'. Disponíveis: {list(BUILTIN_PROFILES.keys())}")
    if isinstance(profile, dict):
        mode_val = profile.get("mode", "single_presenter")
        if isinstance(mode_val, str):
            try:
                mode_enum = TrackingMode(mode_val)
            except ValueError:
                mode_enum = TrackingMode.SINGLE_PRESENTER
        else:
            mode_enum = mode_val
        return TrackingProfile(
            name=profile.get("name", "custom_profile"),
            mode=mode_enum,
            default_center_x=profile.get("default_center_x", DEFAULT_CENTER_X),
            deadzone_px=profile.get("deadzone_px", DEADZONE_PX),
            smooth_factor=profile.get("smooth_factor", SMOOTH_FACTOR),
            max_pan_speed_px_sec=profile.get("max_pan_speed_px_sec", MAX_PAN_VELOCITY_PX_SEC),
            min_person_height=profile.get("min_person_height", 160.0),
            min_detection_score=profile.get("min_detection_score", 0.30),
            stage_x_bounds=tuple(profile.get("stage_x_bounds", (100.0, 1820.0))),
            stage_y_max_head=profile.get("stage_y_max_head", 750.0),
            forbidden_zones=profile.get("forbidden_zones", []),
            camera_cut_threshold_px=profile.get("camera_cut_threshold_px", 280.0),
            speaker_switch_tolerance_px=profile.get("speaker_switch_tolerance_px", 200.0),
            wide_context_anchor_x=profile.get("wide_context_anchor_x"),
        )
    return BUILTIN_PROFILES["generic_single_presenter"]


def is_in_forbidden_zone(p: Dict[str, Any], forbidden_zones: List[Dict[str, Any]]) -> bool:
    """Verifica se um candidato detectado coincide com uma zona de intruso configurada."""
    if not forbidden_zones:
        return False
    cx = p["center_x"]
    y1 = p["box"][1]
    h = p["height"]
    for z in forbidden_zones:
        x_min = z.get("x_min", 0.0)
        x_max = z.get("x_max", 999999.0)
        y1_min = z.get("y1_min", 0.0)
        y1_max = z.get("y1_max", 999999.0)
        max_h = z.get("max_height", 999999.0)
        if (x_min <= cx <= x_max) and (y1_min <= y1 <= y1_max) and (h <= max_h):
            return True
    return False


_ORT_SESSION: Optional[ort.InferenceSession] = None


def get_onnx_session(model_path: Optional[Path | str] = None) -> ort.InferenceSession:
    """Retorna uma sessão ONNX Runtime singleton para inferência leve em CPU."""
    global _ORT_SESSION
    if _ORT_SESSION is not None:
        return _ORT_SESSION

    if model_path is None:
        from .framing import MODEL as model_path  # models/ ou, sem ele, a cópia do repositório (vendor/)
    p = Path(model_path)
    if not p.exists():
        root = Path(__file__).resolve().parent.parent
        p = next((c for c in (root / "models/tracking/yolov5n.onnx", root / "vendor/models/yolov5n.onnx") if c.is_file()), p)
    if not p.exists():
        raise FileNotFoundError(f"Modelo ONNX de detecção não encontrado em: {p.resolve()}")

    session_options = ort.SessionOptions()
    session_options.intra_op_num_threads = 4
    session_options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

    _ORT_SESSION = ort.InferenceSession(
        str(p),
        sess_options=session_options,
        providers=["CPUExecutionProvider"],
    )
    return _ORT_SESSION


def letterbox_image(
    img: np.ndarray, target_size: Tuple[int, int] = (640, 640)
) -> Tuple[np.ndarray, float, int, int]:
    """Redimensiona e aplica padding proporcional na imagem para a entrada do detector."""
    h, w, _ = img.shape
    scale = min(target_size[0] / h, target_size[1] / w)
    nh, nw = int(h * scale), int(w * scale)

    y_indices = (np.linspace(0, h - 1, nh)).astype(int)
    x_indices = (np.linspace(0, w - 1, nw)).astype(int)
    resized = img[y_indices[:, None], x_indices]

    pad_y = (target_size[0] - nh) // 2
    pad_x = (target_size[1] - nw) // 2

    padded = np.full((target_size[0], target_size[1], 3), 114, dtype=np.uint8)
    padded[pad_y : pad_y + nh, pad_x : pad_x + nw] = resized
    return padded, scale, pad_x, pad_y


def nms_boxes(
    boxes: np.ndarray, scores: np.ndarray, iou_threshold: float = 0.45
) -> List[int]:
    """Aplica Non-Maximum Suppression (NMS) com aritmética float32 para evitar overflow."""
    if len(boxes) == 0:
        return []
    boxes = boxes.astype(np.float32)
    scores = scores.astype(np.float32)
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size > 0:
        i = order[0]
        keep.append(i)
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        w = np.maximum(0.0, xx2 - xx1)
        h = np.maximum(0.0, yy2 - yy1)
        inter = w * h
        iou = inter / (areas[i] + areas[order[1:]] - inter)
        inds = np.where(iou <= iou_threshold)[0]
        order = order[inds + 1]
    return keep


def detect_persons_in_frame(
    img: np.ndarray,
    conf_threshold: float = STAGE_MIN_SCORE,
    model_path: Optional[Path | str] = None,
) -> List[Dict[str, Any]]:
    """Detecta pessoas em um frame RGB utilizando o modelo YOLOv5n ONNX."""
    orig_h, orig_w, _ = img.shape
    session = get_onnx_session(model_path)

    padded, scale, pad_x, pad_y = letterbox_image(img)
    blob = padded.astype(np.float16) / np.float16(255.0)
    blob = np.transpose(blob, (2, 0, 1))
    blob = np.expand_dims(blob, axis=0)

    preds = session.run(None, {"images": blob})[0][0].astype(np.float32)
    scores = preds[:, 4] * preds[:, 5]  # obj_conf * class0_conf (person)
    mask = scores > conf_threshold
    if not np.any(mask):
        return []

    filtered_preds = preds[mask]
    filtered_scores = scores[mask]

    cx, cy = filtered_preds[:, 0], filtered_preds[:, 1]
    w, h = filtered_preds[:, 2], filtered_preds[:, 3]

    x1 = np.clip((cx - w / 2.0 - pad_x) / scale, 0, orig_w)
    y1 = np.clip((cy - h / 2.0 - pad_y) / scale, 0, orig_h)
    x2 = np.clip((cx + w / 2.0 - pad_x) / scale, 0, orig_w)
    y2 = np.clip((cy + h / 2.0 - pad_y) / scale, 0, orig_h)

    boxes = np.stack([x1, y1, x2, y2], axis=1)
    keep = nms_boxes(boxes, filtered_scores)

    results = []
    for k in keep:
        results.append({
            "box": [round(float(v), 1) for v in boxes[k]],
            "score": round(float(filtered_scores[k]), 3),
            "center_x": round(float((boxes[k][0] + boxes[k][2]) / 2.0), 1),
            "center_y": round(float((boxes[k][1] + boxes[k][3]) / 2.0), 1),
            "height": round(float(boxes[k][3] - boxes[k][1]), 1),
            "width": round(float(boxes[k][2] - boxes[k][0]), 1),
        })
    return results


def compute_box_iou(b1: List[float], b2: List[float]) -> float:
    """Calcula Intersection over Union (IoU) entre dois bounding boxes [x1, y1, x2, y2]."""
    xx1 = max(b1[0], b2[0])
    yy1 = max(b1[1], b2[1])
    xx2 = min(b1[2], b2[2])
    yy2 = min(b1[3], b2[3])
    w = max(0.0, xx2 - xx1)
    h = max(0.0, yy2 - yy1)
    inter = w * h
    area1 = (b1[2] - b1[0]) * (b1[3] - b1[1])
    area2 = (b2[2] - b2[0]) * (b2[3] - b2[1])
    union = area1 + area2 - inter
    return inter / union if union > 0 else 0.0


def calculate_clip_tracking(
    source_video_path: Path | str,
    start_seconds: float = 0.0,
    end_seconds: Optional[float] = None,
    sample_interval: float = 0.5,
    model_path: Optional[Path | str] = None,
    profile: Optional[Union[TrackingProfile, str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Calcula a trajetória temporal do sujeito e gera a curva de câmera suavizada 9:16.

    Suporta subclips locais (master CRF 16 onde start_seconds=0) ou vídeo de fonte completa
    onde start_seconds e end_seconds são timestamps absolutos da gravação.
    Decodifica sequencialmente a partir de start_seconds para garantir timestamps exatos (sem congelamento de keyframe).
    Permite parametrizar perfis editoriais (single_presenter, multi_speaker, multicamera, wide_context).
    """
    # Resolução do perfil de tracking
    if profile is None:
        p_str = str(source_video_path).lower()
        if "culto" in p_str or "piloto" in p_str:
            prof = BUILTIN_PROFILES["culto_palco_central"]
        else:
            prof = BUILTIN_PROFILES["generic_single_presenter"]
    else:
        prof = get_tracking_profile(profile)

    container = av.open(str(source_video_path))
    stream = container.streams.video[0]
    tb = float(stream.time_base)
    total_duration = float(stream.duration * tb) if stream.duration else 0.0

    if end_seconds is None or end_seconds <= 0:
        end_seconds = total_duration if total_duration > 0 else 999999.0

    actual_duration = float(end_seconds - start_seconds)

    if start_seconds > 0.0:
        # Seek inicial único para o keyframe anterior ao início do corte
        target_pts = int(start_seconds / tb)
        container.seek(target_pts, stream=stream)

    raw_samples: List[Dict[str, Any]] = []
    tracked_x: Optional[float] = None
    tracked_y: Optional[float] = None
    tracked_h: Optional[float] = None
    tracked_box: Optional[List[float]] = None
    consecutive_loss_count = 0

    cur_target_t = start_seconds

    for frame in container.decode(stream):
        if frame.pts is None:
            continue
        pts_t = float(frame.pts * tb)

        # Descarta frames anteriores ao início real do corte
        if pts_t < start_seconds:
            continue

        # Atingiu o próximo instante de amostragem
        if pts_t >= cur_target_t:
            rel_t = round(float(pts_t - start_seconds), 2)
            frame_arr = frame.to_ndarray(format="rgb24")
            persons = detect_persons_in_frame(frame_arr, conf_threshold=prof.min_detection_score, model_path=model_path)

            # Filtra candidatos conforme o perfil ativo
            stage_cands = [
                p for p in persons
                if p["box"][1] < prof.stage_y_max_head
                and p["height"] >= prof.min_person_height
                and prof.stage_x_bounds[0] <= p["center_x"] <= prof.stage_x_bounds[1]
                and not (p["box"][3] > 1000.0 and p["box"][1] > 750.0)
                and not is_in_forbidden_zone(p, prof.forbidden_zones)
            ]

            chosen: Optional[Dict[str, Any]] = None

            if tracked_x is None:
                # Inicialização / Re-aquisição após corte de câmera
                def init_score(p: Dict[str, Any]) -> float:
                    if is_in_forbidden_zone(p, prof.forbidden_zones):
                        return -10.0
                    center_dist = abs(p["center_x"] - prof.default_center_x)
                    return -(center_dist / 300.0) + (p["height"] / 400.0) + p["score"] * 0.4

                if stage_cands:
                    stage_cands.sort(key=init_score, reverse=True)
                    if init_score(stage_cands[0]) > -5.0:
                        chosen = stage_cands[0]
            else:
                # Se for modo MULTICAMERA, verifica se houve corte de ângulo da transmissão
                if prof.mode == TrackingMode.MULTICAMERA:
                    cand_near_center = [
                        p for p in stage_cands
                        if abs(p["center_x"] - prof.default_center_x) < 300.0
                    ]
                    if cand_near_center:
                        best_center = max(cand_near_center, key=lambda p: p["score"])
                        if abs(best_center["center_x"] - tracked_x) > prof.camera_cut_threshold_px:
                            chosen = best_center

                if chosen is None:
                    # Associação temporal estrita de identidade
                    valid_matches = []
                    for p in stage_cands:
                        if is_in_forbidden_zone(p, prof.forbidden_zones):
                            continue

                        dist_x = abs(p["center_x"] - tracked_x)
                        dist_y = abs(p["center_y"] - tracked_y) if tracked_y else 0.0
                        dist_h = abs(p["height"] - tracked_h) if tracked_h else 0.0
                        iou = compute_box_iou(p["box"], tracked_box) if tracked_box else 0.0

                        if dist_x <= 220.0 and dist_y <= 160.0:
                            match_score = (
                                2.0 * iou
                                - (dist_x / 100.0)
                                - (dist_h / 200.0)
                                + p["score"] * 0.2
                            )
                            # Rejeição explícita de scores inválidos ou negativos
                            if match_score > 0.0:
                                valid_matches.append((match_score, dist_x, p))

                    if valid_matches:
                        valid_matches.sort(key=lambda item: item[0], reverse=True)
                        chosen = valid_matches[0][2]
                    elif prof.mode == TrackingMode.MULTI_SPEAKER:
                        # Em modo multi_speaker, permite transição suave para outro participante ativo
                        speaker_cands = [
                            p for p in stage_cands
                            if abs(p["center_x"] - tracked_x) > prof.speaker_switch_tolerance_px
                            and p["score"] >= 0.40
                        ]
                        if speaker_cands:
                            speaker_cands.sort(key=lambda p: p["score"], reverse=True)
                            chosen = speaker_cands[0]
                    else:
                        # Tolerância secundária para passadas rápidas ou oclusão temporária
                        wider_matches = [
                            p for p in stage_cands
                            if abs(p["center_x"] - tracked_x) <= 300.0
                            and abs(p["center_y"] - (tracked_y or p["center_y"])) <= 200.0
                            and not is_in_forbidden_zone(p, prof.forbidden_zones)
                            and p["score"] >= 0.40
                        ]
                        if wider_matches:
                            wider_matches.sort(key=lambda p: abs(p["center_x"] - tracked_x))
                            chosen = wider_matches[0]
                        else:
                            # Nenhuma pessoa próxima válida: entra em coasting amortecido
                            chosen = None

            if chosen is not None:
                tracked_x = chosen["center_x"]
                tracked_y = chosen["center_y"]
                tracked_h = chosen["height"]
                tracked_box = chosen["box"]
                consecutive_loss_count = 0
                raw_samples.append({
                    "t": rel_t,
                    "detected": True,
                    "preacher_x": tracked_x,
                    "box": tracked_box,
                    "score": chosen["score"],
                })
            else:
                consecutive_loss_count += 1
                if consecutive_loss_count >= 4:
                    tracked_x = None
                    tracked_y = None
                    tracked_h = None
                    tracked_box = None

                raw_samples.append({
                    "t": rel_t,
                    "detected": False,
                    "preacher_x": tracked_x,  # coasting ou None
                    "box": tracked_box,
                    "score": 0.0,
                })

            cur_target_t += sample_interval

        if pts_t >= end_seconds:
            break

    container.close()

    # Preenchimento de falhas curtas de detecção (interpolação temporal)
    detected_indices = [i for i, s in enumerate(raw_samples) if s["detected"]]
    if not detected_indices:
        raise ValueError(f"Nenhum sujeito/pregador detectado na gravação: {source_video_path}")

    # Extrapolação segura nas bordas se o início ou fim perdeu detecção temporária
    first_idx = detected_indices[0]
    last_idx = detected_indices[-1]
    for i in range(0, first_idx):
        raw_samples[i]["preacher_x"] = raw_samples[first_idx]["preacher_x"]
        raw_samples[i]["box"] = raw_samples[first_idx]["box"]
    for i in range(last_idx + 1, len(raw_samples)):
        raw_samples[i]["preacher_x"] = raw_samples[last_idx]["preacher_x"]
        raw_samples[i]["box"] = raw_samples[last_idx]["box"]

    # Interpolação linear de lacunas internas
    for k in range(len(detected_indices) - 1):
        idx1 = detected_indices[k]
        idx2 = detected_indices[k + 1]
        gap = idx2 - idx1
        if gap > 1:
            x1 = raw_samples[idx1]["preacher_x"]
            x2 = raw_samples[idx2]["preacher_x"]
            for step in range(1, gap):
                alpha = step / gap
                interp_x = x1 + alpha * (x2 - x1)
                raw_samples[idx1 + step]["preacher_x"] = round(float(interp_x), 1)

    # Cálculo da curva cinematográfica de câmera 9:16 (Auto-Reframe com Smooth Pan)
    cam_positions: List[Dict[str, Any]] = []
    init_cam = (
        prof.wide_context_anchor_x
        if (prof.mode == TrackingMode.WIDE_CONTEXT and prof.wide_context_anchor_x is not None)
        else raw_samples[0]["preacher_x"]
    )
    current_cam = np.clip(init_cam, MIN_CAMERA_X, MAX_CAMERA_X)
    max_step_per_sample = prof.max_pan_speed_px_sec * sample_interval

    for s in raw_samples:
        if prof.mode == TrackingMode.WIDE_CONTEXT and prof.wide_context_anchor_x is not None:
            dist_from_anchor = abs(s["preacher_x"] - prof.wide_context_anchor_x)
            if dist_from_anchor > prof.deadzone_px:
                target_x = np.clip(s["preacher_x"], MIN_CAMERA_X, MAX_CAMERA_X)
            else:
                target_x = prof.wide_context_anchor_x
        else:
            target_x = np.clip(s["preacher_x"], MIN_CAMERA_X, MAX_CAMERA_X)

        diff = target_x - current_cam
        if abs(diff) > prof.deadzone_px:
            step = (diff - np.sign(diff) * prof.deadzone_px) * prof.smooth_factor
            step = np.clip(step, -max_step_per_sample, max_step_per_sample)
            current_cam += step

        current_cam = np.clip(current_cam, MIN_CAMERA_X, MAX_CAMERA_X)
        cam_positions.append({
            "t": s["t"],
            "x": round(float(current_cam), 2),
            "preacher_x": s["preacher_x"],
            "detected": s["detected"],
            "box": s.get("box"),
        })

    cam_xs = [c["x"] for c in cam_positions]
    delta_x = round(float(max(cam_xs) - min(cam_xs)), 2)

    # Avaliação das métricas da Barreira de Qualidade Independente
    validation_res = validate_tracking_independent(
        cam_positions,
        actual_duration,
        forbidden_zones=prof.forbidden_zones,
        profile=prof,
    )

    return {
        "clip_duration": round(actual_duration, 2),
        "sample_interval": sample_interval,
        "tracking_profile": prof.name,
        "tracking_mode": prof.mode.value,
        "min_camera_x": round(float(min(cam_xs)), 2),
        "max_camera_x": round(float(max(cam_xs)), 2),
        "mean_camera_x": round(float(np.mean(cam_xs)), 2),
        "pan_range_px": delta_x,
        "is_dynamic": delta_x > 15.0,
        "detection_rate": validation_res["detection_rate"],
        "max_loss_gap_seconds": validation_res["max_loss_gap_seconds"],
        "max_pan_speed_px_sec": validation_res["max_pan_speed_px_sec"],
        "subject_contained_rate": validation_res["subject_contained_rate"],
        "is_valid_for_review": validation_res["is_valid"],
        "validation_issues": validation_res["issues"],
        "keyframes": [{"t": c["t"], "x": c["x"]} for c in cam_positions],
        "raw_samples": cam_positions,
    }


def validate_tracking_independent(
    samples: List[Dict[str, Any]],
    clip_duration: float,
    ground_truth_anchors: Optional[List[Dict[str, Any]]] = None,
    forbidden_zones: Optional[List[Dict[str, Any]]] = None,
    remotion_keyframes: Optional[List[Dict[str, Any]]] = None,
    profile: Optional[Union[TrackingProfile, str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Executa a Barreira de Qualidade Independente contra falhas de tracking e auto-validação.

    Diferente de métricas auto-referenciais que apenas comparam a câmera com o alvo que o
    próprio tracker escolheu, esta barreira aplica verificações estritamente independentes:
    1. Rejeição de zonas proibidas de intrusos (ex: músicos sentados no flanco esquerdo).
    2. Validação contra âncoras/ground truth visuais independentes do pregador real.
    3. Fidelidade matemática de consumo no Remotion (sem desvio entre Python e frontend).
    4. Limites físicos estritos de crop 9:16 (303.75 <= x <= 1616.25).
    5. Continuidade de movimento (velocidade <= 220 px/s, ausência de chicotadas).
    6. Taxa de detecção real e gaps de oclusão.
    7. Fail-closed: qualquer incerteza espacial resulta em 'needs_review' ou 'blocked'.
    """
    issues: List[str] = []
    warnings: List[str] = []

    prof = get_tracking_profile(profile) if profile is not None else None

    # Zonas de exclusão ativas: se especificadas explicitamente usa as passadas;
    # se não, extrai do perfil; se profile for None, usa o perfil de palco central para manter retrocompatibilidade com testes do piloto
    if forbidden_zones is not None:
        active_forbidden = forbidden_zones
    elif prof is not None:
        active_forbidden = prof.forbidden_zones
    else:
        active_forbidden = BUILTIN_PROFILES["culto_palco_central"].forbidden_zones

    if not samples:
        return {
            "is_valid": False,
            "status": "blocked",
            "issues": ["Nenhuma amostra de tracking fornecida."],
            "warnings": [],
            "detection_rate": 0.0,
            "max_loss_gap_seconds": 0.0,
            "max_pan_speed_px_sec": 0.0,
            "subject_contained_rate": 0.0,
            "anchor_accuracy_rate": 0.0,
        }

    # 1. Limites físicos do crop
    for s in samples:
        x = s.get("x")
        if x is None or np.isnan(x) or np.isinf(x) or x < MIN_CAMERA_X or x > MAX_CAMERA_X:
            issues.append(f"Coordenada de câmera inválida ou fora dos limites físicos: x={x}")
            break

    # 2. Continuidade de velocidade
    max_speed = 0.0
    allowed_max_speed = (prof.max_pan_speed_px_sec if prof else MAX_PAN_VELOCITY_PX_SEC) + 50.0
    cam_cut_thresh = prof.camera_cut_threshold_px if prof else 300.0

    for i in range(len(samples) - 1):
        dt = samples[i + 1]["t"] - samples[i]["t"]
        if dt > 0.001:
            speed = abs(samples[i + 1]["x"] - samples[i]["x"]) / dt
            p_prev = samples[i].get("preacher_x") or samples[i]["x"]
            p_next = samples[i + 1].get("preacher_x") or samples[i + 1]["x"]
            is_camera_cut = abs(p_next - p_prev) > cam_cut_thresh

            if not is_camera_cut and speed > max_speed:
                max_speed = speed
            if speed > allowed_max_speed and not is_camera_cut:
                issues.append(
                    f"Salto brusco excessivo detectado em t={samples[i+1]['t']}s: {speed:.1f} px/s (máx permitido: {allowed_max_speed:.1f} px/s)"
                )
                break

    # 3. Taxa de detecção e maior lacuna de perda
    detected_count = sum(1 for s in samples if s.get("detected", False))
    detection_rate = round(float(detected_count / len(samples)), 3)

    cur_gap = 0.0
    max_gap = 0.0
    for i in range(len(samples)):
        if not samples[i].get("detected", False):
            if i > 0:
                cur_gap += samples[i]["t"] - samples[i - 1]["t"]
            else:
                cur_gap += 0.5
            if cur_gap > max_gap:
                max_gap = cur_gap
        else:
            cur_gap = 0.0

    max_gap = round(float(max_gap), 2)
    if detection_rate < 0.85:
        issues.append(f"Taxa de detecção do pregador insuficiente: {detection_rate*100:.1f}% (mínimo: 85%)")
    if max_gap > 2.5:
        issues.append(f"Perda prolongada de detecção do pregador: {max_gap:.1f}s consecutivos (máx: 2.5s)")
    elif max_gap > 1.8:
        warnings.append(f"Lacuna de detecção elevada de {max_gap:.1f}s consecutivos requer revisão humana.")

    # 4. Detecção de Intruso / Zona Proibida Desacoplada
    consecutive_intruder_count = 0
    max_consecutive_intruder = 0
    if active_forbidden:
        for s in samples:
            b = s.get("box")
            cx = s.get("preacher_x") or s.get("x")
            cand = {
                "center_x": cx,
                "box": b if b is not None else [cx - 50.0, 500.0, cx + 50.0, 900.0],
                "height": (b[3] - b[1]) if b is not None else 400.0,
            }
            if is_in_forbidden_zone(cand, active_forbidden):
                consecutive_intruder_count += 1
                if consecutive_intruder_count > max_consecutive_intruder:
                    max_consecutive_intruder = consecutive_intruder_count
            else:
                consecutive_intruder_count = 0

        if max_consecutive_intruder >= 3:
            issues.append(
                f"Troca de identidade detectada: tracker travou em intruso/zona proibida por {max_consecutive_intruder*0.5:.1f}s consecutivos."
            )

    # 5. Validação contra Âncoras / Ground Truth Visuais Independentes
    anchor_accuracy_rate = 1.0
    if ground_truth_anchors:
        anchors_contained = 0
        total_anchors = len(ground_truth_anchors)
        for anchor in ground_truth_anchors:
            target_t = anchor["t"]
            gt_x = anchor["x"]
            # Encontra a amostra mais próxima no tempo
            closest_sample = min(samples, key=lambda s: abs(s["t"] - target_t))
            cam_x = closest_sample["x"]
            crop_left = cam_x - HALF_CROP_WIDTH
            crop_right = cam_x + HALF_CROP_WIDTH

            # Pregador real deve estar contido na janela visível (+-15 px tolerância)
            if (crop_left - 15.0) <= gt_x <= (crop_right + 15.0):
                anchors_contained += 1
            else:
                label_info = f" ({anchor.get('label')})" if anchor.get("label") else ""
                issues.append(
                    f"Falha de contenção do pregador real na âncora independente t={target_t:.1f}s{label_info}: "
                    f"pregador em x={gt_x:.1f}, janela do crop [{crop_left:.1f}, {crop_right:.1f}] (cam_x={cam_x:.1f})."
                )

        anchor_accuracy_rate = round(float(anchors_contained / total_anchors), 3) if total_anchors > 0 else 1.0

    # 6. Correspondência com Trajetória do Remotion
    if remotion_keyframes:
        for k in remotion_keyframes:
            kt = k["t"]
            closest_sample = min(samples, key=lambda s: abs(s["t"] - kt))
            if abs(closest_sample["t"] - kt) < 0.1:
                diff = abs(k["x"] - closest_sample["x"])
                if diff > 0.5:
                    issues.append(
                        f"Divergência entre trajetória exportada e Remotion em t={kt:.1f}s: "
                        f"py={closest_sample['x']:.2f}, remotion={k['x']:.2f} (diff={diff:.2f} px)."
                    )
                    break

    # 7. Contenção interna do sujeito detectado (sinal diagnóstico auxiliar)
    contained_count = 0
    total_checked = 0
    for s in samples:
        box = s.get("box")
        cam_x = s.get("x")
        if box is not None and cam_x is not None:
            total_checked += 1
            crop_left = cam_x - HALF_CROP_WIDTH
            crop_right = cam_x + HALF_CROP_WIDTH
            preacher_cx = (box[0] + box[2]) / 2.0
            if (crop_left - 15.0) <= preacher_cx <= (crop_right + 15.0):
                contained_count += 1

    subject_contained_rate = (
        round(float(contained_count / total_checked), 3) if total_checked > 0 else 1.0
    )
    if subject_contained_rate < 0.95:
        issues.append(
            f"Alvo rastreado fora do enquadramento vertical 9:16: contido em apenas {subject_contained_rate*100:.1f}% das amostras"
        )

    # Decisão de Status Ortogonal
    if len(issues) > 0:
        is_valid = False
        status = "blocked"
    elif len(warnings) > 0:
        is_valid = False  # Fail-closed: incerteza não se converte em aprovação automática!
        status = "needs_review"
    else:
        is_valid = True
        status = "passed"

    return {
        "is_valid": is_valid,
        "status": status,
        "detection_rate": detection_rate,
        "max_loss_gap_seconds": max_gap,
        "max_pan_speed_px_sec": round(float(max_speed), 1),
        "subject_contained_rate": subject_contained_rate,
        "anchor_accuracy_rate": anchor_accuracy_rate,
        "issues": issues,
        "warnings": warnings,
    }


def validate_tracking_trajectory(
    samples: List[Dict[str, Any]],
    clip_duration: float,
    profile: Optional[Union[TrackingProfile, str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Validador retrocompatível que delega para a barreira independente."""
    return validate_tracking_independent(samples, clip_duration, profile=profile)


def draw_bounding_box(
    arr: np.ndarray,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    color: Tuple[int, int, int],
    thickness: int = 3,
) -> None:
    """Desenha retângulo colorido sobre array numpy RGB24."""
    h, w, _ = arr.shape
    ix1 = max(0, min(w - 1, int(round(x1))))
    ix2 = max(0, min(w - 1, int(round(x2))))
    iy1 = max(0, min(h - 1, int(round(y1))))
    iy2 = max(0, min(h - 1, int(round(y2))))
    t = thickness
    arr[max(0, iy1 - t) : min(h, iy1 + t), ix1:ix2] = color
    arr[max(0, iy2 - t) : min(h, iy2 + t), ix1:ix2] = color
    arr[iy1:iy2, max(0, ix1 - t) : min(w, ix1 + t)] = color
    arr[iy1:iy2, max(0, ix2 - t) : min(w, ix2 + t)] = color


def save_ndarray_as_png(arr: np.ndarray, output_path: Path | str) -> None:
    """Exporta um array numpy RGB24 como imagem PNG usando pipe ffmpeg direto."""
    p = Path(output_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    h, w, _ = arr.shape
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{w}x{h}",
        "-i",
        "pipe:0",
        "-vframes",
        "1",
        str(p),
    ]
    proc = subprocess.run(cmd, input=arr.tobytes(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise RuntimeError(f"Falha ao gerar PNG em {p}: {proc.stderr.decode('utf-8', errors='ignore')}")


def generate_diagnostic_images(
    video_path: Path | str,
    tracking_data: Dict[str, Any],
    output_dir: Path | str,
    timestamps: Optional[List[float]] = None,
) -> List[Path]:
    """Gera imagens de diagnóstico visual mostrando bounding box (verde) e crop 9:16 (ciano).
    Usa decodificação precisa para que o frame renderizado corresponda exatamente ao timestamp solicitado.
    """
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    generated_files: List[Path] = []

    container = av.open(str(video_path))
    stream = container.streams.video[0]
    tb = float(stream.time_base)
    duration = tracking_data["clip_duration"]

    keyframes = tracking_data["keyframes"]
    raw_samples = tracking_data.get("raw_samples", [])

    if timestamps is None:
        timestamps = [0.0, duration * 0.25, duration * 0.50, duration * 0.75, max(0.0, duration - 0.5)]

    # Ordena os timestamps para decodificação sequencial eficiente
    sorted_ts = sorted(list(set(round(float(t), 2) for t in timestamps)))

    cur_idx = 0
    for frame in container.decode(stream):
        if frame.pts is None:
            continue
        pts_t = float(frame.pts * tb)
        if cur_idx >= len(sorted_ts):
            break

        target_t = sorted_ts[cur_idx]
        if pts_t >= target_t:
            frame_arr = frame.to_ndarray(format="rgb24")
            t = target_t

            # Encontra a posição da câmera interpolada em t
            cam_x = DEFAULT_CENTER_X
            for k in range(len(keyframes) - 1):
                if keyframes[k]["t"] <= t <= keyframes[k + 1]["t"]:
                    alpha = (t - keyframes[k]["t"]) / (keyframes[k + 1]["t"] - keyframes[k]["t"])
                    cam_x = keyframes[k]["x"] + alpha * (keyframes[k + 1]["x"] - keyframes[k]["x"])
                    break

            # Encontra o bounding box correspondente mais próximo
            box = None
            for s in raw_samples:
                if abs(s["t"] - t) <= 0.6 and s.get("box") is not None:
                    box = s["box"]
                    break

            diag_frame = frame_arr.copy()
            crop_left = cam_x - HALF_CROP_WIDTH
            crop_right = cam_x + HALF_CROP_WIDTH

            # 1. Desenha Crop 9:16 em Ciano (0, 220, 255)
            draw_bounding_box(diag_frame, crop_left, 0, crop_right, FRAME_HEIGHT - 1, (0, 220, 255), thickness=4)

            # 2. Desenha Eixo Central de Câmera em Amarelo (255, 230, 0)
            draw_bounding_box(diag_frame, cam_x - 1, 0, cam_x + 1, FRAME_HEIGHT - 1, (255, 230, 0), thickness=2)

            # 3. Desenha Bounding Box do Pregador em Verde (0, 255, 100)
            if box is not None:
                draw_bounding_box(diag_frame, box[0], box[1], box[2], box[3], (0, 255, 100), thickness=3)

            out_name = f"{Path(video_path).stem}-diag-t{int(t):03d}s.png"
            out_file = out_dir / out_name
            save_ndarray_as_png(diag_frame, out_file)
            generated_files.append(out_file)

            cur_idx += 1

    container.close()
    return generated_files
    return generated_files


def save_tracking_manifest(
    output_json_path: Path | str,
    all_tracking: Dict[str, Any],
) -> None:
    """Salva os dados de tracking em formato JSON canônico legível pelo pipeline."""
    p = Path(output_json_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(all_tracking, f, indent=2, ensure_ascii=False)


def export_remotion_tracking_ts(
    output_ts_path: Path | str,
    all_tracking: Dict[str, Any],
) -> None:
    """Exporta automaticamente o arquivo TypeScript consumido pelo Remotion Studio."""
    p = Path(output_ts_path)
    p.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "// Autogenerated smooth camera tracking trajectories for ClipForge vertical compositions",
        "export interface TrackingKeyframe {",
        "  t: number; // relative time in seconds",
        "  x: number; // camera horizontal center in 1920-width coordinate space",
        "}",
        "",
        "export interface ClipTrackingData {",
        "  clip_id: string;",
        "  version: number;",
        "  clip_duration: number;",
        "  sample_interval: number;",
        "  min_camera_x: number;",
        "  max_camera_x: number;",
        "  mean_camera_x: number;",
        "  pan_range_px: number;",
        "  is_dynamic: boolean;",
        "  keyframes: TrackingKeyframe[];",
        "}",
        "",
        "export const allTrackingData: Record<string, ClipTrackingData> = {",
    ]

    for cid, data in all_tracking.items():
        kfs = data.get("keyframes", [])
        lines.append(f'  "{cid}": {{')
        lines.append(f'    "clip_id": "{cid}",')
        lines.append(f'    "version": {data.get("version", 1)},')
        lines.append(f'    "clip_duration": {data.get("clip_duration", 0.0)},')
        lines.append(f'    "sample_interval": {data.get("sample_interval", 0.5)},')
        lines.append(f'    "min_camera_x": {data.get("min_camera_x", 960.0)},')
        lines.append(f'    "max_camera_x": {data.get("max_camera_x", 960.0)},')
        lines.append(f'    "mean_camera_x": {data.get("mean_camera_x", 960.0)},')
        lines.append(f'    "pan_range_px": {data.get("pan_range_px", 0.0)},')
        lines.append(f'    "is_dynamic": {"true" if data.get("is_dynamic") else "false"},')
        lines.append('    "keyframes": [')
        for kf in kfs:
            lines.append(f'      {{ "t": {kf["t"]}, "x": {kf["x"]} }},')
        lines.append("    ]")
        lines.append("  },")

    lines.append("};")
    lines.append("")
    lines.append("export function getInterpolatedCameraX(tracking: ClipTrackingData | undefined, relSeconds: number): number {")
    lines.append("  if (!tracking || !tracking.keyframes || tracking.keyframes.length === 0) {")
    lines.append("    return 960.0; // default geometric center")
    lines.append("  }")
    lines.append("  const kfs = tracking.keyframes;")
    lines.append("  if (relSeconds <= kfs[0].t) {")
    lines.append("    return kfs[0].x;")
    lines.append("  }")
    lines.append("  if (relSeconds >= kfs[kfs.length - 1].t) {")
    lines.append("    return kfs[kfs.length - 1].x;")
    lines.append("  }")
    lines.append("  for (let i = 0; i < kfs.length - 1; i++) {")
    lines.append("    const k0 = kfs[i];")
    lines.append("    const k1 = kfs[i + 1];")
    lines.append("    if (relSeconds >= k0.t && relSeconds <= k1.t) {")
    lines.append("      const alpha = (relSeconds - k0.t) / (k1.t - k0.t);")
    lines.append("      return k0.x + alpha * (k1.x - k0.x);")
    lines.append("    }")
    lines.append("  }")
    lines.append("  return 960.0;")
    lines.append("}")
    lines.append("")

    with open(p, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main() -> int:
    """CLI para processamento e validação de auto-reframe para todos os cortes autorizados."""
    import argparse

    parser = argparse.ArgumentParser(description="ClipForge Cinematic Tracking & Quality Barrier")
    parser.add_argument(
        "--job-dir",
        type=str,
        default="jobs/culto-2026-10-25-piloto-v2",
        help="Diretório do job ativo",
    )
    parser.add_argument(
        "--model",
        type=str,
        default="models/tracking/yolov5n.onnx",
        help="Caminho do modelo ONNX",
    )
    args = parser.parse_args()

    job_path = Path(args.job_dir)
    plan_path = job_path / "edit-plan.json"
    if not plan_path.exists():
        print(f"Erro: {plan_path} não encontrado.")
        return 1

    with open(plan_path, "r", encoding="utf-8-sig") as f:
        plan = json.load(f)

    session = get_onnx_session(args.model)
    clips = plan.get("clips", [])
    print(f"ClipForge Tracking — Processando {len(clips)} cortes em {job_path}...")

    all_tracking: Dict[str, Any] = {}
    stills_dir = work(job_path, "renders-tecnico") / "review-final-v2" / "diagnostic_stills"
    stills_dir.mkdir(parents=True, exist_ok=True)

    for idx, c in enumerate(clips, 1):
        cid = c["id"]
        v_path = Path(f"public/masters/{cid}-master.mp4")
        if not v_path.exists():
            print(f"[{idx}/{len(clips)}] AVISO: Master não encontrado: {v_path}")
            continue

        print(f"[{idx}/{len(clips)}] Rastreando {cid} ({v_path.name})...")
        t_data = calculate_clip_tracking(
            source_video_path=v_path,
            start_seconds=0.0,
            end_seconds=None,
            sample_interval=0.5,
            model_path=args.model,
        )
        t_data["version"] = c.get("version", 1)
        all_tracking[cid] = t_data

        status_str = "APROVADO" if t_data["is_valid_for_review"] else "REJEITADO"
        print(
            f"  -> {status_str}: Detecção: {t_data['detection_rate']*100:.1f}%, "
            f"No Crop: {t_data['subject_contained_rate']*100:.1f}%, "
            f"Pan: [{t_data['min_camera_x']:.1f}..{t_data['max_camera_x']:.1f}] ({t_data['pan_range_px']:.1f} px)"
        )

    out_json = job_path / "tracking_manifest.json"
    save_tracking_manifest(out_json, all_tracking)
    print(f"\nManifesto de tracking salvo em: {out_json}")

    out_ts = Path("remotion/tracking/index.ts")
    export_remotion_tracking_ts(out_ts, all_tracking)
    print(f"Trajetórias Remotion exportadas em: {out_ts}")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())

