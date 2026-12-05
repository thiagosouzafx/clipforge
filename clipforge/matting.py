"""Recorte seletivo 'Atrás da Pessoa' via Robust Video Matting ONNX (C2) com cache e fallback."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

import av
import numpy as np

from .finishing import build_timeline_map
from .runtime import file_sha256, read_json, write_json

MODEL_TAG = "rvm_mobilenetv3_fp32_v1"


def resolve_rvm_model_path(
    workspace: Path | str = ".",
    explicit_path: Path | str | None = None,
) -> Path | None:
    """Resolve o peso local do Robust Video Matting ONNX sem baixar nada em tempo de produção."""
    candidates: list[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path))
    env_path = os.environ.get("CLIPFORGE_RVM_MODEL")
    if env_path:
        candidates.append(Path(env_path))
    ws = Path(workspace).resolve()
    candidates.append(ws / "weights" / "rvm_mobilenetv3_fp32.onnx")
    candidates.append(Path(__file__).resolve().parent.parent / "weights" / "rvm_mobilenetv3_fp32.onnx")
    for cand in candidates:
        if cand.is_file() and cand.stat().st_size > 1_000_000:
            return cand.resolve()
    return None


def auto_downsample_ratio(height: int, width: int) -> float:
    """Mantém o lado maior perto de 960 px para preservar cabelo, mãos e microfone."""
    return min(960.0 / max(1, height, width), 1.0)


def _framing_slice_for_window(
    clip: dict[str, Any],
    start_frame: int,
    end_frame: int,
    framing_segments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Extrai somente o enquadramento ativo sobre a janela para compor a chave de cache."""
    pres = clip.get("presentation", {}) or {}
    info: dict[str, Any] = {}
    if "staticCameraX" in pres:
        info["staticCameraX"] = pres["staticCameraX"]
    if pres.get("scenes"):
        info["scenes"] = [
            s for s in pres["scenes"]
            if int(s.get("endFrame", 10**9)) > start_frame and int(s.get("startFrame", 0)) < end_frame
        ]
    if framing_segments:
        info["framingSegments"] = [
            {
                "startFrame": s.get("startFrame"),
                "endFrame": s.get("endFrame"),
                "cameraX": s.get("topCameraX", s.get("cameraX")),
                "shot": s.get("sourceShotType", s.get("source_shot_type")),
                "speaker": s.get("activeSpeaker", s.get("active_speaker")),
            }
            for s in framing_segments
            if int(s.get("endFrame", 10**9)) > start_frame and int(s.get("startFrame", 0)) < end_frame
        ]
    return info


def compute_matte_cache_key(
    *,
    source_sha256: str,
    source_start: float,
    source_end: float,
    framing_slice: dict[str, Any],
    fps: float = 30.0,
) -> str:
    """Chave determinística: reutiliza o alfa enquanto fonte, intervalo e enquadramento forem válidos."""
    payload = {
        "model": MODEL_TAG,
        "source_sha256": source_sha256,
        "source_start": round(float(source_start), 4),
        "source_end": round(float(source_end), 4),
        "fps": round(float(fps), 3),
        "framing": framing_slice,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return sha256(encoded).hexdigest()


def select_matting_windows(
    plan: dict[str, Any],
    clip: dict[str, Any],
    *,
    t_map: dict[str, Any] | None = None,
    framing_segments: list[dict[str, Any]] | None = None,
    fps: float = 30.0,
) -> list[dict[str, Any]]:
    """Seleciona exclusivamente as janelas de destaque marcadas para Atrás da Pessoa."""
    pres = clip.get("presentation", {}) or {}
    schema_ver = str(plan.get("schema_version") or "2.0")
    edit_style = pres.get("editStyle") or {}
    cues = edit_style.get("cues") or []
    clip_behind_cfg = pres.get("behindPerson")
    clip_default_enabled = bool(
        isinstance(clip_behind_cfg, dict) and clip_behind_cfg.get("enabled")
    ) or clip_behind_cfg is True

    if schema_ver == "2.0" and not clip_default_enabled and not any(c.get("behindPerson") for c in cues):
        return []

    clip_start = float(clip["source_start_seconds"])
    windows: list[dict[str, Any]] = []
    for idx, cue in enumerate(cues):
        cue_enabled = cue.get("behindPerson")
        if cue_enabled is False:
            continue
        if cue_enabled is None and not clip_default_enabled:
            continue
        # Cutaways substituem a imagem de base inteira e não fazem sentido com recorte da cena principal
        if cue.get("cutawayFrame") is not None:
            continue

        start_frame = int(cue["startFrame"])
        end_frame = int(cue["endFrame"])
        if end_frame <= start_frame:
            continue

        clip_t0 = start_frame / fps
        clip_t1 = end_frame / fps
        src_t0 = clip_start + clip_t0
        src_t1 = clip_start + clip_t1

        slices_info: list[dict[str, float]] = []
        if t_map and t_map.get("slices"):
            for sl in t_map["slices"]:
                o0 = float(sl["output_start"])
                o1 = float(sl["output_end"])
                if o1 <= clip_t0 or o0 >= clip_t1:
                    continue
                sub_o0 = max(o0, clip_t0)
                sub_o1 = min(o1, clip_t1)
                off0 = sub_o0 - o0
                off1 = sub_o1 - o0
                slices_info.append({
                    "source_start": round(float(sl["source_start"]) + off0, 4),
                    "source_end": round(float(sl["source_start"]) + off1, 4),
                })
            if slices_info:
                src_t0 = slices_info[0]["source_start"]
                src_t1 = slices_info[-1]["source_end"]
        else:
            slices_info = [{"source_start": round(src_t0, 4), "source_end": round(src_t1, 4)}]

        framing_slice = _framing_slice_for_window(clip, start_frame, end_frame, framing_segments)
        cut_offsets = []
        for s in framing_slice.get("scenes", []) + framing_slice.get("framingSegments", []):
            sf = int(s.get("startFrame", start_frame))
            if start_frame < sf < end_frame:
                cut_offsets.append(sf - start_frame)

        windows.append({
            "cue_index": idx,
            "start_frame": start_frame,
            "end_frame": end_frame,
            "source_start": round(src_t0, 4),
            "source_end": round(src_t1, 4),
            "slices": slices_info,
            "framing": framing_slice,
            "framing_cut_offsets": sorted(set(cut_offsets)),
            "cue_text": cue.get("text", ""),
        })

    return windows


def evaluate_matte_frames(
    alpha_frames: list[np.ndarray],
    *,
    camera_cut_indices: set[int] | None = None,
    min_fg_ratio: float = 0.03,
    max_fg_ratio: float = 0.94,
    min_temporal_iou: float = 0.50,
    max_halo_ratio: float = 0.58,
) -> dict[str, Any]:
    """Confere qualidade do alfa (cabelo/halo, mãos/movimento e troca brusca de pessoa)."""
    if not alpha_frames:
        return {
            "passed": False,
            "frame_count": 0,
            "failure_reasons": ["empty_matte_frames"],
        }

    cuts = camera_cut_indices or set()
    fg_ratios: list[float] = []
    halo_ratios: list[float] = []
    temporal_ious: list[float] = []
    prev_mask: np.ndarray | None = None

    for idx, alpha in enumerate(alpha_frames):
        mask = alpha >= 0.5
        fg_ratio = float(np.mean(mask))
        fg_ratios.append(fg_ratio)

        active = alpha > 0.08
        semi = (alpha > 0.15) & (alpha < 0.85)
        active_px = int(np.sum(active))
        halo_ratios.append(float(np.sum(semi) / max(1, active_px)))

        if prev_mask is not None:
            # Ignora transições esperadas exatamente num corte de câmera registrado
            if idx not in cuts and (idx - 1) not in cuts:
                inter = int(np.sum(mask & prev_mask))
                union = int(np.sum(mask | prev_mask))
                iou = 1.0 if union == 0 else float(inter / union)
                temporal_ious.append(iou)
        prev_mask = mask

    med_fg = float(np.median(fg_ratios))
    max_fg = float(np.max(fg_ratios))
    min_iou = float(min(temporal_ious)) if temporal_ious else 1.0
    max_halo = float(np.max(halo_ratios))

    reasons: list[str] = []
    if med_fg < min_fg_ratio:
        reasons.append("foreground_empty")
    if max_fg > max_fg_ratio:
        reasons.append("foreground_flooded")
    if min_iou < min_temporal_iou:
        reasons.append("temporal_instability_or_person_swap")
    if max_halo > max_halo_ratio:
        reasons.append("excessive_alpha_halo")

    return {
        "passed": len(reasons) == 0,
        "frame_count": len(alpha_frames),
        "median_fg_ratio": round(med_fg, 4),
        "max_fg_ratio": round(max_fg, 4),
        "min_temporal_iou": round(min_iou, 4),
        "max_halo_ratio": round(max_halo, 4),
        "failure_reasons": reasons,
    }


def _extract_cfr_window(
    source_path: Path,
    slices: list[dict[str, float]],
    out_mp4: Path,
    *,
    fps: float = 30.0,
    clip_start: float | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
) -> None:
    """Extrai exatamente os quadros em CFR 30fps alinhados ao relógio do corte mestre."""
    if len(slices) == 1 and clip_start is not None and start_frame is not None and end_frame is not None:
        sl = slices[0]
        rel_end_dur = max(0.05, float(sl["source_end"]) - float(clip_start) + 0.15)
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{float(clip_start):.4f}",
            "-t", f"{rel_end_dur:.4f}",
            "-i", str(source_path),
            "-an", "-vf", f"fps={fps:g},trim=start_frame={start_frame}:end_frame={end_frame},setpts=PTS-STARTPTS",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "10", "-pix_fmt", "yuv420p",
            str(out_mp4),
        ]
    elif len(slices) == 1:
        sl = slices[0]
        dur = max(0.034, float(sl["source_end"]) - float(sl["source_start"]))
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{float(sl['source_start']):.4f}",
            "-i", str(source_path),
            "-t", f"{dur:.4f}",
            "-an", "-vf", f"fps={fps:g},setpts=PTS-STARTPTS",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "10", "-pix_fmt", "yuv420p",
            str(out_mp4),
        ]
    else:
        inputs: list[str] = []
        v_parts: list[str] = []
        for idx, sl in enumerate(slices):
            dur = max(0.034, float(sl["source_end"]) - float(sl["source_start"]))
            inputs.extend(["-ss", f"{float(sl['source_start']):.4f}", "-t", f"{dur:.4f}", "-i", str(source_path)])
            v_parts.append(f"[{idx}:v]fps={fps:g},setpts=PTS-STARTPTS[v{idx}]")
        concat = "".join(f"[v{i}]" for i in range(len(slices))) + f"concat=n={len(slices)}:v=1:a=0[vout]"
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inputs,
            "-filter_complex", ";".join([*v_parts, concat]),
            "-map", "[vout]", "-an",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "10", "-pix_fmt", "yuv420p",
            str(out_mp4),
        ]
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=120)


def _save_verify_strip(rgb_mid: np.ndarray, alpha_mid: np.ndarray, out_png: Path) -> None:
    """Gera tira visual comparativa (Original | Alfa | Composto atrás de faixa laranja) para auditoria."""
    h, w, _ = rgb_mid.shape
    a = alpha_frames_clip(alpha_mid)[..., None]
    gray_a = np.repeat((a * 255.0).astype(np.uint8), 3, axis=2)
    bg = rgb_mid.astype(np.float32) * 0.35
    bg[int(h * 0.42) : int(h * 0.56), :, :] = np.array([249.0, 115.0, 22.0], dtype=np.float32)
    comp = np.clip(rgb_mid.astype(np.float32) * a + bg * (1.0 - a), 0.0, 255.0).astype(np.uint8)
    strip = np.concatenate([rgb_mid, gray_a, comp], axis=1)
    sw = strip.shape[1]
    out_png.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{sw}x{h}", "-i", "-",
            "-vf", "scale='min(1620,iw)':-2",
            "-frames:v", "1", "-update", "1", str(out_png),
        ],
        input=strip.tobytes(),
        check=True,
        capture_output=True,
        timeout=60,
    )


def alpha_frames_clip(arr: np.ndarray) -> np.ndarray:
    return np.clip(arr, 0.0, 1.0)


def run_rvm_on_window(
    source_path: Path,
    slices: list[dict[str, float]],
    out_mov: Path,
    *,
    model_path: Path,
    fps: float = 30.0,
    clip_start: float | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
    camera_cut_offsets: set[int] | None = None,
    downsample_ratio: float | None = None,
    verify_png: Path | None = None,
    onnx_session: Any | None = None,
) -> dict[str, Any]:
    """Executa RVM ONNX numa janela específica, valida qualidade e gera ProRes 4444 com alfa."""
    import onnxruntime as ort

    sess = onnx_session or ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    out_mov.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="clipforge-rvm-") as tmp_dir:
        tmp = Path(tmp_dir)
        window_mp4 = tmp / "window.mp4"
        _extract_cfr_window(
            source_path,
            slices,
            window_mp4,
            fps=fps,
            clip_start=clip_start,
            start_frame=start_frame,
            end_frame=end_frame,
        )

        container = av.open(str(window_mp4))
        stream = container.streams.video[0]
        w = int(stream.width)
        h = int(stream.height)
        ratio = np.array(
            [downsample_ratio if downsample_ratio is not None else auto_downsample_ratio(h, w)],
            dtype=np.float32,
        )
        rec = [np.zeros((1, 1, 1, 1), dtype=np.float32)] * 4

        rgba_frames: list[np.ndarray] = []
        alpha_list: list[np.ndarray] = []
        mid_rgb: np.ndarray | None = None
        mid_alpha: np.ndarray | None = None

        decoded = [frame.to_ndarray(format="rgb24") for frame in container.decode(video=0)]
        container.close()

        mid_idx = len(decoded) // 2
        for idx, rgb in enumerate(decoded):
            src = (rgb.astype(np.float32) / 255.0).transpose(2, 0, 1)[None]
            _fgr, pha, *rec = sess.run(
                None,
                {
                    "src": src,
                    "r1i": rec[0],
                    "r2i": rec[1],
                    "r3i": rec[2],
                    "r4i": rec[3],
                    "downsample_ratio": ratio,
                },
            )
            a = np.clip(pha[0, 0], 0.0, 1.0)
            alpha_list.append(a)
            rgba = np.empty((h, w, 4), dtype=np.uint8)
            rgba[:, :, :3] = rgb
            rgba[:, :, 3] = np.round(a * 255.0).astype(np.uint8)
            rgba_frames.append(rgba)
            if idx == mid_idx:
                mid_rgb = rgb
                mid_alpha = a

        quality = evaluate_matte_frames(alpha_list, camera_cut_indices=camera_cut_offsets)
        if verify_png and mid_rgb is not None and mid_alpha is not None:
            _save_verify_strip(mid_rgb, mid_alpha, verify_png)

        if not quality["passed"]:
            if out_mov.exists():
                out_mov.unlink()
            return {
                "status": "fallback",
                "fallback": True,
                "reason": ";".join(quality["failure_reasons"]),
                "quality": quality,
                "downsample_ratio": float(ratio[0]),
            }

        temp_mov = tmp / "fg.mov"
        proc = subprocess.Popen(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-r", f"{fps:g}", "-i", "-",
                "-filter_complex",
                "[0:v]split[rgb][alp];[alp]alphaextract,gblur=sigma=0.85[as];[rgb][as]alphamerge,format=yuva444p10le[v]",
                "-map", "[v]",
                "-c:v", "prores_ks", "-profile:v", "4444", "-alpha_bits", "16", "-qscale:v", "7",
                "-vendor", "apl0", str(temp_mov),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert proc.stdin is not None
        for rgba in rgba_frames:
            proc.stdin.write(rgba.tobytes())
        proc.stdin.close()
        stderr = proc.stderr.read().decode("utf-8", errors="ignore") if proc.stderr else ""
        rc = proc.wait(timeout=180)
        if rc != 0 or not temp_mov.is_file():
            return {
                "status": "fallback",
                "fallback": True,
                "reason": f"prores_encode_failed:{stderr[-200:]}",
                "quality": quality,
                "downsample_ratio": float(ratio[0]),
            }
        shutil.copy2(temp_mov, out_mov)

    return {
        "status": "ok",
        "fallback": False,
        "quality": quality,
        "width": w,
        "height": h,
        "downsample_ratio": float(ratio[0]),
    }


def generate_matting_for_clip(
    job_dir: Path | str,
    clip_id: str,
    *,
    workspace: Path | str = ".",
    model_path: Path | str | None = None,
    framing_segments: list[dict[str, Any]] | None = None,
    fps: float = 30.0,
    write_verify_strips: bool = True,
) -> dict[str, Any]:
    """Processa janelas selecionadas de Atrás da Pessoa com cache por (fonte, intervalo, enquadramento)."""
    job = Path(job_dir).resolve()
    ws = Path(workspace).resolve()
    plan = read_json(job / "edit-plan.json")
    clip = next((c for c in plan["clips"] if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError(f"Corte '{clip_id}' ausente no plano.")

    source = (job / plan["source"]["path"]).resolve()
    pres = clip.get("presentation", {}) or {}
    t_map = None
    if pres.get("sourceIntervals"):
        transcript_data = read_json(job / "transcript.json") if (job / "transcript.json").is_file() else None
        t_map = build_timeline_map(
            pres["sourceIntervals"],
            transcript=transcript_data,
            media_path=source if source.is_file() else None,
        )

    if framing_segments is None:
        fp_v2 = job / "framing_plan_v2.json"
        if fp_v2.is_file():
            for row in read_json(fp_v2).get("clips", []):
                if row.get("clip_id") == clip_id and row.get("version") == clip["version"]:
                    framing_segments = row.get("segments")
                    break

    windows = select_matting_windows(
        plan, clip, t_map=t_map, framing_segments=framing_segments, fps=fps
    )
    mattes_dir = job / "mattes"
    mattes_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = mattes_dir / f"{clip_id}-v{clip['version']}.json"

    if not windows:
        manifest = {"clip_id": clip_id, "version": clip["version"], "overlays": []}
        write_json(manifest_path, manifest)
        return manifest

    source_sha = plan["source"].get("sha256") or (file_sha256(source) if source.is_file() else "missing")
    resolved_model = resolve_rvm_model_path(ws, model_path)
    overlays: list[dict[str, Any]] = []

    for win in windows:
        cue_idx = win["cue_index"]
        key = compute_matte_cache_key(
            source_sha256=source_sha,
            source_start=win["source_start"],
            source_end=win["source_end"],
            framing_slice=win["framing"],
            fps=fps,
        )
        mov_name = f"{clip_id}-cue{cue_idx}-{key[:12]}.mov"
        mov_path = mattes_dir / mov_name
        sidecar_path = mattes_dir / f"{clip_id}-cue{cue_idx}-{key[:12]}.matte.json"
        verify_path = mattes_dir / f"{clip_id}-cue{cue_idx}-{key[:12]}.verify.png" if write_verify_strips else None

        # Reutiliza alfa em cache enquanto fonte, intervalo e enquadramento baterem exatamente
        if sidecar_path.is_file():
            cached = read_json(sidecar_path)
            if cached.get("cache_key") == key:
                if cached.get("status") == "ok" and mov_path.is_file():
                    overlays.append({
                        "cueIndex": cue_idx,
                        "startFrame": win["start_frame"],
                        "endFrame": win["end_frame"],
                        "matteSrc": f"mattes/{mov_name}",
                        "fallback": False,
                        "status": "ok",
                        "cacheKey": key,
                        "reused": True,
                        "quality": cached.get("quality"),
                    })
                    continue
                if cached.get("status") == "fallback":
                    overlays.append({
                        "cueIndex": cue_idx,
                        "startFrame": win["start_frame"],
                        "endFrame": win["end_frame"],
                        "fallback": True,
                        "status": "fallback",
                        "reason": cached.get("reason", "cached_fallback"),
                        "cacheKey": key,
                        "reused": True,
                        "quality": cached.get("quality"),
                    })
                    continue

        if resolved_model is None or not source.is_file():
            fallback_reason = "rvm_model_missing" if resolved_model is None else "source_missing"
            sidecar = {
                "cache_key": key,
                "status": "fallback",
                "fallback": True,
                "reason": fallback_reason,
            }
            write_json(sidecar_path, sidecar)
            overlays.append({
                "cueIndex": cue_idx,
                "startFrame": win["start_frame"],
                "endFrame": win["end_frame"],
                "fallback": True,
                "status": "fallback",
                "reason": fallback_reason,
                "cacheKey": key,
                "reused": False,
            })
            continue

        res = run_rvm_on_window(
            source,
            win["slices"],
            mov_path,
            model_path=resolved_model,
            fps=fps,
            clip_start=(None if pres.get("sourceIntervals") else float(clip["source_start_seconds"])),
            start_frame=win["start_frame"],
            end_frame=win["end_frame"],
            camera_cut_offsets=set(win["framing_cut_offsets"]),
            verify_png=verify_path,
        )
        sidecar = {"cache_key": key, **res}
        write_json(sidecar_path, sidecar)

        overlay_row: dict[str, Any] = {
            "cueIndex": cue_idx,
            "startFrame": win["start_frame"],
            "endFrame": win["end_frame"],
            "fallback": bool(res.get("fallback")),
            "status": res["status"],
            "cacheKey": key,
            "reused": False,
            "quality": res.get("quality"),
        }
        if not overlay_row["fallback"]:
            overlay_row["matteSrc"] = f"mattes/{mov_name}"
        else:
            overlay_row["reason"] = res.get("reason", "quality_check_failed")
        overlays.append(overlay_row)

    manifest = {
        "clip_id": clip_id,
        "version": clip["version"],
        "model": str(resolved_model) if resolved_model else None,
        "overlays": overlays,
    }
    write_json(manifest_path, manifest)
    return manifest


def load_matting_overlays(job_dir: Path | str, clip_id: str, version: int) -> list[dict[str, Any]]:
    manifest_path = Path(job_dir).resolve() / "mattes" / f"{clip_id}-v{version}.json"
    if not manifest_path.is_file():
        return []
    return list(read_json(manifest_path).get("overlays") or [])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Executa RVM ONNX seletivo em janelas Atrás da Pessoa.")
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("generate")
    p_run.add_argument("--job-dir", required=True, type=Path)
    p_run.add_argument("--clip", action="append")
    p_run.add_argument("--workspace", type=Path, default=Path.cwd())
    p_run.add_argument("--model", type=Path)

    args = parser.parse_args(argv)
    try:
        plan = read_json(args.job_dir / "edit-plan.json")
        target_ids = args.clip or [c["id"] for c in plan["clips"] if c.get("curation_status") == "passed"]
        out = [
            generate_matting_for_clip(
                args.job_dir, cid, workspace=args.workspace, model_path=args.model
            )
            for cid in target_ids
        ]
        print(json.dumps({"status": "executed", "results": out}, ensure_ascii=False, indent=2))
        return 0
    except Exception as err:
        print(json.dumps({"status": "failed", "error": str(err)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
