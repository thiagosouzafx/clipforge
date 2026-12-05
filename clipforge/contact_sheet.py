"""Geração de contact sheets rotulados (B1) para inspeção visual rápida por corte e versão."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

from .jobpaths import work
from .production import adaptive_props, runtime_paths, vertical_props
from .runtime import read_json, write_json
from .studio import load_proxy_manifest


FPS = 30
DEFAULT_HEADER_H = 74
DEFAULT_CARD_LABEL_H = 52
DEFAULT_FOOTER_H = 44


def _escape_drawtext(text: str) -> str:
    """Escapa caracteres especiais do filtro drawtext do FFmpeg sem quebrar pontuação."""
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\u2019")
        .replace("%", "\\%")
        .replace(",", "\\,")
    )


def _format_sec(seconds: float) -> str:
    m, s = divmod(max(0.0, float(seconds)), 60.0)
    return f"{int(m):02d}:{s:05.2f}"


def plan_contact_sheet_frames(
    clip: dict[str, Any],
    *,
    framing_segments: list[dict[str, Any]] | None = None,
    fps: int = FPS,
) -> list[dict[str, Any]]:
    """Define os instantes-chave rotulados do contact sheet (capa, hook, ênfase, tratamento e trocas de plano)."""
    start_sec = float(clip["source_start_seconds"])
    end_sec = float(clip["source_end_seconds"])
    total_frames = max(1, round((end_sec - start_sec) * fps))
    pres = clip.get("presentation", {})
    cards: list[dict[str, Any]] = []
    seen_roles: set[tuple[str, int]] = set()

    def _add(role: str, frame: int, title: str, detail: str) -> None:
        clamped = max(0, min(total_frames - 1, int(frame)))
        # Evita duplicar exatamente mesmo quadro e mesmo papel
        if (role, clamped) in seen_roles:
            return
        seen_roles.add((role, clamped))
        cards.append({
            "role": role,
            "frame": clamped,
            "timestamp_seconds": round(start_sec + (clamped / fps), 2),
            "clip_seconds": round(clamped / fps, 2),
            "title": title,
            "detail": detail,
        })

    # 1. Capa escolhida em coverFrame (frame 0 do render contém o layout <Cover> quando há openingHook)
    cover_frame = int(pres.get("coverFrame", 0))
    has_hook = bool(pres.get("openingHook"))
    if has_hook or "coverFrame" in pres:
        _add(
            "cover",
            0 if has_hook else cover_frame,
            f"CAPA · coverFrame {cover_frame}",
            f"f={cover_frame} ({_format_sec(start_sec + cover_frame / fps)})",
        )

    # 2. Hook já assentado e legível (~1.1s após início)
    if has_hook:
        hook_f = min(total_frames - 1, round(1.1 * fps))
        hook_model = str(pres["openingHook"].get("model", "podcast")).upper()
        _add(
            "hook",
            hook_f,
            f"HOOK {hook_model} LEGÍVEL",
            f"frame {hook_f} ({_format_sec(start_sec + hook_f / fps)})",
        )

    # 3. Legenda com ênfase (ou fala representativa)
    emphasis = pres.get("emphasisWords") or []
    preset_name = pres.get("captionPreset", "widescreen-clean")
    if emphasis:
        first_em = emphasis[0]
        em_rel_f = round((float(first_em["sourceStart"]) - start_sec + 0.08) * fps)
        _add(
            "emphasis",
            em_rel_f,
            f"ÊNFASE \"{first_em['word']}\" ({preset_name})",
            f"frame {max(0, min(total_frames - 1, em_rel_f))} · seg {first_em['segmentId']}",
        )
        if len(emphasis) > 1:
            second_em = emphasis[-1]
            em2_rel_f = round((float(second_em["sourceStart"]) - start_sec + 0.08) * fps)
            if abs(em2_rel_f - em_rel_f) >= 25:
                _add(
                    "emphasis",
                    em2_rel_f,
                    f"ÊNFASE \"{second_em['word']}\" ({preset_name})",
                    f"frame {max(0, min(total_frames - 1, em2_rel_f))} · seg {second_em['segmentId']}",
                )
    else:
        mid_f = min(total_frames - 1, round(min(3.5, (end_sec - start_sec) * 0.4) * fps))
        _add("caption", mid_f, f"LEGENDA ({preset_name})", f"frame {mid_f}")

    # 4. Momentos relevantes de EditTreatment
    edit_style = pres.get("editStyle")
    if edit_style:
        style_name = str(edit_style.get("style", "")).upper()
        for cue in (edit_style.get("cues") or [])[:2]:
            sf = int(cue.get("startFrame", 0))
            ef = int(cue.get("endFrame", sf + 1))
            mid = round((sf + ef) * 0.5)
            _add(
                "treatment",
                mid,
                f"ESTILO {style_name}",
                f"\"{cue.get('text', '')[:24]}\" · f{sf}-{ef}",
            )

    # 5. Trocas de enquadramento: sempre incluir um quadro de cada lado (antes e depois da troca)
    scenes = pres.get("scenes") or []
    if len(scenes) > 1:
        for i in range(1, len(scenes)):
            prev_s = scenes[i - 1]
            cur_s = scenes[i]
            if prev_s.get("cameraX") != cur_s.get("cameraX"):
                boundary = int(cur_s.get("startFrame", 0))
                b_before = max(0, boundary - 2)
                b_after = min(total_frames - 1, boundary + 2)
                _add(
                    "framing_before",
                    b_before,
                    f"TROCA ANTES f{boundary}",
                    f"camX={prev_s.get('cameraX')} -> {cur_s.get('cameraX')}",
                )
                _add(
                    "framing_after",
                    b_after,
                    f"TROCA DEPOIS f{boundary}",
                    f"camX={cur_s.get('cameraX')} · f{b_after}",
                )

    if framing_segments and len(framing_segments) > 1:
        def _seg_start_frame(seg: dict[str, Any]) -> int:
            if "startFrame" in seg:
                return int(seg["startFrame"])
            secs = float(seg.get("startSeconds", seg.get("start_seconds", start_sec)))
            return round((secs - start_sec) * fps)

        for i in range(1, len(framing_segments)):
            prev_seg = framing_segments[i - 1]
            cur_seg = framing_segments[i]
            changed = (
                prev_seg.get("cameraX", prev_seg.get("camera_x"))
                != cur_seg.get("cameraX", cur_seg.get("camera_x"))
                or prev_seg.get("sourceShotType", prev_seg.get("source_shot_type"))
                != cur_seg.get("sourceShotType", cur_seg.get("source_shot_type"))
                or prev_seg.get("activeSpeaker", prev_seg.get("active_speaker"))
                != cur_seg.get("activeSpeaker", cur_seg.get("active_speaker"))
            )
            if changed:
                boundary = _seg_start_frame(cur_seg)
                b_before = max(0, boundary - 2)
                b_after = min(total_frames - 1, boundary + 2)
                p_lbl = prev_seg.get("activeSpeaker", prev_seg.get("sourceShotType", "anterior"))
                c_lbl = cur_seg.get("activeSpeaker", cur_seg.get("sourceShotType", "seguinte"))
                _add(
                    "framing_before",
                    b_before,
                    f"ENQUADRAMENTO ANTES f{boundary}",
                    f"{p_lbl} -> {c_lbl} (f{b_before})",
                )
                _add(
                    "framing_after",
                    b_after,
                    f"ENQUADRAMENTO DEPOIS f{boundary}",
                    f"ativo: {c_lbl} (f{b_after})",
                )

    return cards


def compose_contact_sheet_grid(
    cards: list[dict[str, Any]],
    output_path: Path | str,
    *,
    header_title: str,
    footer_note: str = "Inspeção visual rápida — a prévia em movimento continua sendo a referência de ritmo e sincronia.",
    workspace: Path | str = ".",
    columns: int = 3,
    tile_w: int = 360,
    tile_h: int = 640,
) -> Path:
    """Monta a grade PNG rotulada usando FFmpeg e fontes locais sem dependências Python extras."""
    if not cards:
        raise ValueError("Nenhuma carta fornecida para montar contact sheet.")
    ws = Path(workspace).resolve()
    out = Path(output_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    cols = max(1, min(columns, len(cards)))
    rows = (len(cards) + cols - 1) // cols
    cell_w = tile_w + 16
    cell_h = tile_h + DEFAULT_CARD_LABEL_H + 16
    grid_w = cols * cell_w
    grid_h = rows * cell_h
    total_h = DEFAULT_HEADER_H + grid_h + DEFAULT_FOOTER_H

    bold_font = "public/fonts/poppins/Poppins-SemiBold.ttf"
    reg_font = "public/fonts/inter/Inter.ttf"
    if not (ws / bold_font).is_file() or not (ws / reg_font).is_file():
        raise FileNotFoundError(f"Fontes locais ausentes em {ws / 'public/fonts'}")

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        inputs: list[str] = []
        flt_parts: list[str] = []
        cell_labels: list[str] = []

        # Base de fundo para header/grid/footer
        inputs.extend(["-f", "lavfi", "-i", f"color=c=#0b101b:s={grid_w}x{total_h}:d=1"])

        for idx, card in enumerate(cards):
            img_p = Path(card["image_path"]).resolve()
            if not img_p.is_file():
                raise FileNotFoundError(f"Quadro ausente para contact sheet: {img_p}")
            inputs.extend(["-i", str(img_p)])
            in_idx = idx + 1
            title_esc = _escape_drawtext(str(card["title"])[:36])
            detail_esc = _escape_drawtext(str(card["detail"])[:42])
            lbl = f"c{idx}"
            flt_parts.append(
                f"[{in_idx}:v]"
                f"scale={tile_w}:{tile_h}:force_original_aspect_ratio=decrease,"
                f"pad={cell_w}:{cell_h}:(ow-iw)/2:8:color=#111827,"
                f"drawbox=x=8:y={8 + tile_h}:w={tile_w}:h={DEFAULT_CARD_LABEL_H}:color=#0f172a@0.95:t=fill,"
                f"drawtext=fontfile='{bold_font}':text='{title_esc}':fontcolor=#fb923c:fontsize=16:x=16:y={14 + tile_h},"
                f"drawtext=fontfile='{reg_font}':text='{detail_esc}':fontcolor=#e2e8f0:fontsize=13:x=16:y={35 + tile_h}"
                f"[{lbl}]"
            )
            cell_labels.append(lbl)

        # Completa última linha com células vazias caso total não seja múltiplo de cols
        empty_needed = (rows * cols) - len(cards)
        for e_i in range(empty_needed):
            lbl = f"ce{e_i}"
            inputs.extend(["-f", "lavfi", "-i", f"color=c=#0b101b:s={cell_w}x{cell_h}:d=1"])
            e_idx = 1 + len(cards) + e_i
            flt_parts.append(f"[{e_idx}:v]copy[{lbl}]")
            cell_labels.append(lbl)

        layout_positions = []
        for idx in range(rows * cols):
            c_col = idx % cols
            c_row = idx // cols
            layout_positions.append(f"{c_col * cell_w}_{c_row * cell_h}")

        if rows * cols > 1:
            flt_parts.append(
                "".join(f"[{l}]" for l in cell_labels)
                + f"xstack=inputs={len(cell_labels)}:layout={'|'.join(layout_positions)}[grid]"
            )
        else:
            flt_parts.append(f"[{cell_labels[0]}]copy[grid]")

        hdr_esc = _escape_drawtext(header_title[:72])
        ftr_esc = _escape_drawtext(footer_note[:100])
        flt_parts.append(
            f"[0:v][grid]overlay=0:{DEFAULT_HEADER_H},"
            f"drawbox=x=0:y=0:w={grid_w}:h={DEFAULT_HEADER_H}:color=#0f172a:t=fill,"
            f"drawtext=fontfile='{bold_font}':text='{hdr_esc}':fontcolor=#f8fafc:fontsize=16:x=24:y=24,"
            f"drawbox=x=0:y={DEFAULT_HEADER_H + grid_h}:w={grid_w}:h={DEFAULT_FOOTER_H}:color=#090d16:t=fill,"
            f"drawtext=fontfile='{reg_font}':text='{ftr_esc}':fontcolor=#94a3b8:fontsize=13:x=24:y={DEFAULT_HEADER_H + grid_h + 15}[sheet]"
        )

        temp_out = tmp / "sheet.png"
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y", *inputs,
                "-filter_complex", ";".join(flt_parts),
                "-map", "[sheet]", "-frames:v", "1", "-update", "1", str(temp_out),
            ],
            cwd=str(ws),
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        shutil.copy2(temp_out, out)
    return out


def generate_contact_sheet(
    job_dir: Path | str,
    clip_id: str,
    *,
    workspace: Path | str = ".",
    browser_executable: Path | str | None = None,
) -> dict[str, Any]:
    """Captura os quadros-chave reais no Remotion e gera a grade rotulada do corte e versão."""
    job = Path(job_dir).resolve()
    ws = Path(workspace).resolve()
    plan = read_json(job / "edit-plan.json")
    clip = next((c for c in plan["clips"] if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError(f"Corte '{clip_id}' ausente no plano.")

    framing_file = job / "framing_plan_v2.json"
    framing_map = {}
    if framing_file.exists():
        framing_map = {item["clip_id"]: item for item in read_json(framing_file).get("clips", [])}
    f_entry = framing_map.get(clip_id)
    f_segments = (
        f_entry.get("segments", [])
        if f_entry and f_entry.get("version") == clip["version"]
        else []
    )

    planned = plan_contact_sheet_frames(clip, framing_segments=f_segments)
    manifest = {m["clip_id"]: m for m in load_proxy_manifest(job)}
    proxy = manifest.get(clip_id)
    if not proxy:
        raise ValueError(f"Proxy ausente para '{clip_id}'. Execute studio prepare-all/ensure-proxy antes.")

    in_sec = float(clip["source_start_seconds"])
    out_sec = float(clip["source_end_seconds"])
    raw_url = proxy.get("relative_url", f"proxies/{clip_id}-proxy.mp4")
    video_src = "proxies/" + raw_url.split("proxies/")[-1] if "proxies/" in raw_url else raw_url
    media_override = {
        "videoSrc": video_src,
        "proxyHeadroomStart": float(proxy.get("headroom_start", in_sec)),
        "proxyHeadroomEnd": float(proxy.get("headroom_end", out_sec)),
        "showHud": False,
    }

    if f_segments:
        comp_id = f"{clip_id}-preview-vertical"
        props = {**adaptive_props(clip, f_segments), **media_override}
    else:
        comp_id = f"{clip_id}-vertical"
        pres = clip.get("presentation", {})
        props = {
            **vertical_props(clip),
            **{k: pres[k] for k in ("staticCameraX", "scenes") if k in pres},
            **media_override,
        }

    node_bin, _, default_browser = runtime_paths(ws, browser_executable)
    batch_script = ws / "remotion/scripts/render_batch.mjs"
    if not batch_script.is_file():
        raise FileNotFoundError(f"Helper Remotion ausente: {batch_script}")

    sheets_dir = work(job, "contact-sheets")
    sheets_dir.mkdir(parents=True, exist_ok=True)
    out_png = sheets_dir / f"{clip_id}-v{clip['version']}.png"
    out_meta = sheets_dir / f"{clip_id}-v{clip['version']}.json"

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        stills_req = []
        for idx, card in enumerate(planned):
            frame_png = tmp / f"f{idx:02d}-{card['frame']}.png"
            card["image_path"] = str(frame_png)
            stills_req.append({
                "id": comp_id,
                "frame": card["frame"],
                "output": str(frame_png),
                "props": props,
            })

        batch_spec = tmp / "batch.json"
        write_json(batch_spec, {
            "entryPoint": str((ws / "remotion/index.ts").resolve()),
            "publicDir": str((ws / "public").resolve()),
            "browserExecutable": str(default_browser),
            "stills": stills_req,
        })
        subprocess.run(
            [node_bin, str(batch_script), "--spec", str(batch_spec)],
            cwd=str(ws),
            check=True,
            capture_output=True,
            text=True,
            timeout=180,
        )

        pres = clip.get("presentation", {})
        hook_model = (pres.get("openingHook") or {}).get("model", "sem-hook")
        caption_preset = pres.get("captionPreset", "widescreen-clean")
        edit_name = (pres.get("editStyle") or {}).get("style", "natural")
        header = (
            f"{clip_id} · v{clip['version']} · Hook {hook_model} · "
            f"Legenda {caption_preset} · Estilo {edit_name}"
        )
        auto_cols = 2 if len(planned) in {2, 4} else 3
        compose_contact_sheet_grid(planned, out_png, header_title=header, workspace=ws, columns=auto_cols)

    clean_cards = [
        {k: v for k, v in card.items() if k != "image_path"}
        for card in planned
    ]
    payload = {
        "clip_id": clip_id,
        "version": clip["version"],
        "composition": comp_id,
        "image": str(out_png),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cards": clean_cards,
    }
    write_json(out_meta, payload)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gera contact sheets rotulados por corte e versão.")
    parser.add_argument("--job-dir", required=True, type=Path)
    parser.add_argument("--clip", action="append", help="IDs específicos; omita para todos os 'passed'.")
    parser.add_argument("--workspace", type=Path, default=Path("."))
    parser.add_argument("--browser-executable", type=Path, default=None)
    args = parser.parse_args(argv)

    plan = read_json(Path(args.job_dir) / "edit-plan.json")
    targets = set(args.clip or [c["id"] for c in plan["clips"] if c.get("curation_status") == "passed"])
    generated = []
    for clip_id in sorted(targets):
        generated.append(
            generate_contact_sheet(
                args.job_dir,
                clip_id,
                workspace=args.workspace,
                browser_executable=args.browser_executable,
            )
        )
    print(json.dumps({"status": "executed", "count": len(generated), "sheets": generated}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
