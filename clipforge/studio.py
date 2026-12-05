"""
clipforge.studio
================

Orquestração técnica e gestão de proxies para revisão interativa no Remotion Studio.
Permite preparar automaticamente todas as composições elegíveis, gerar e expandir
proxies sob demanda (com headroom seguro) e manter o sincronismo com os timestamps
absolutos do sermão original.
"""

from __future__ import annotations

from .jobpaths import work
import argparse
from contextlib import redirect_stdout, redirect_stderr
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional


DEFAULT_JOB_DIR = Path("jobs/dra-bruna-faria-2026-10-28") if Path("jobs/dra-bruna-faria-2026-10-28").exists() else Path("jobs/culto-2026-10-25-piloto-v2")
DEFAULT_HEADROOM = 35.0  # Margem padrão de segurança antes e depois do corte (segundos)


def resolve_candidate_limits(candidate: Dict[str, Any]) -> tuple[float, float, float]:
    """
    Resolve os limites temporais (in_point, out_point, duration) de forma resiliente:
      1. start_seconds e end_seconds (formato canônico V4 / adjudicado)
      2. in_point_seconds e out_point_seconds (formato edit-plan)
      3. recommended_window: start_time e end_time (formato V1/V2)
    """
    in_pt = None
    out_pt = None

    if candidate.get("start_seconds") is not None:
        in_pt = float(candidate["start_seconds"])
    elif candidate.get("in_point_seconds") is not None:
        in_pt = float(candidate["in_point_seconds"])
    elif isinstance(candidate.get("recommended_window"), dict):
        in_pt = float(candidate["recommended_window"].get("start_time", 0.0))

    if candidate.get("end_seconds") is not None:
        out_pt = float(candidate["end_seconds"])
    elif candidate.get("out_point_seconds") is not None:
        out_pt = float(candidate["out_point_seconds"])
    elif isinstance(candidate.get("recommended_window"), dict):
        out_pt = float(candidate["recommended_window"].get("end_time", 0.0))

    if in_pt is None or out_pt is None:
        raise ValueError(f"Não foi possível resolver limites para o candidato {candidate.get('id', candidate)}")

    duration = round(out_pt - in_pt, 3)
    return round(in_pt, 3), round(out_pt, 3), duration


def resolve_source_video(job_dir: Path, source_video: Optional[Path] = None) -> Path:
    """Resolve o arquivo de vídeo original do job dinamicamente a partir de source.json ou argumento."""
    plan = load_canonical_plan(job_dir)
    if plan is not None:
        planned_source = (job_dir / plan["source"]["path"]).resolve()
        if source_video is not None and source_video.resolve() != planned_source:
            raise ValueError("A fonte informada diverge do edit-plan.json.")
        if not planned_source.is_file():
            raise FileNotFoundError(planned_source)
        return planned_source
    if source_video is not None:
        if not source_video.is_file():
            raise FileNotFoundError(source_video)
        return source_video
    source_json_path = job_dir / "source.json"
    if source_json_path.exists():
        try:
            with open(source_json_path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
                p_str = data.get("source_identity", {}).get("path") or data.get("inspection", {}).get("source_path")
                if p_str:
                    p = Path(p_str)
                    if p.exists():
                        return p
        except Exception:
            pass
    raise FileNotFoundError(f"Fonte do trabalho {job_dir} ausente. Informe --source-video.")


def load_catalog(job_dir: Path) -> Dict[str, Any]:
    catalog_file = job_dir / "expanded-candidates-catalog.json"
    if not catalog_file.exists():
        plan_file = job_dir / "edit-plan.json"
        if plan_file.exists():
            with open(plan_file, "r", encoding="utf-8-sig") as f:
                plan_data = json.load(f)
                candidates = []
                for clip in plan_data.get("clips", []):
                    c = dict(clip)
                    c["id"] = clip.get("clip_id")
                    c["theme_title"] = clip.get("title")
                    c["core_argument"] = clip.get("theme")
                    c["start_seconds"] = clip.get("in_point_seconds")
                    c["end_seconds"] = clip.get("out_point_seconds")
                    candidates.append(c)
                return {"candidates": candidates}
        raise FileNotFoundError(f"Catálogo não encontrado em {catalog_file}")
    with open(catalog_file, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def load_canonical_plan(job_dir: Path) -> Optional[Dict[str, Any]]:
    path = job_dir / "edit-plan.json"
    if not path.exists():
        return None
    plan = json.loads(path.read_text(encoding="utf-8-sig"))
    clips = plan.get("clips", [])
    if clips and all("clip_id" in clip and "in_point_seconds" in clip and "id" not in clip for clip in clips):
        return None  # Historical jobs used their own format, even with a schema_version field.
    from .gatekeeper import Gatekeeper

    Gatekeeper().validator.validate(plan)
    return plan


def get_passed_candidates(job_dir: Path) -> List[Dict[str, Any]]:
    """
    Carrega todos os candidatos elegíveis para o Remotion Studio.
    Inclui:
      - Candidatos com veredito 'passa' ou 'passa_com_calibracao_v4'.
      - Candidatos com parecer editorial 'revisar' que ainda estejam pendentes de decisão humana,
        mantendo-os disponíveis para inspeção no Studio como 'pending'.
      - Candidatos aprovados por humano (human_decision == 'approved', ex: clip-06 e clip-07 V3).
    Não transforma aprovação de subagentes em aprovação humana.
    """
    plan = load_canonical_plan(job_dir)
    if plan is not None:
        return [
            dict(clip, start_seconds=clip["source_start_seconds"],
                 end_seconds=clip["source_end_seconds"], core_argument=clip["central_idea"],
                 adjudicated_verdict="passa")
            for clip in plan["clips"]
            if clip["curation_status"] == "passed" and clip["human_decision"] in {"pending", "approved"}
        ]

    catalog = load_catalog(job_dir)
    candidates = catalog.get("candidates", [])

    # Sincronizar com edit-plan para preservar status de aprovação humana e versões canônicas
    plan_path = job_dir / "edit-plan.json"
    plan_clips = {}
    if plan_path.exists():
        try:
            with open(plan_path, "r", encoding="utf-8-sig") as f:
                plan_data = json.load(f)
                plan_clips = {c["clip_id"]: c for c in plan_data.get("clips", [])}
        except Exception:
            pass

    studio_list = []
    for c in candidates:
        cid = c.get("id") or c.get("clip_id")
        verdict = c.get("adjudicated_verdict", "")
        human_dec = c.get("human_decision", "pending")

        if cid in plan_clips:
            p = plan_clips[cid]
            if p.get("human_decision") == "approved":
                human_dec = "approved"
            if "version" in p:
                c["version"] = p["version"]
            if "in_point_seconds" in p and "start_seconds" not in c:
                c["start_seconds"] = p["in_point_seconds"]
            if "out_point_seconds" in p and "end_seconds" not in c:
                c["end_seconds"] = p["out_point_seconds"]

        # Critério amplo de inclusão para inspeção humana no Studio
        is_eligible = (
            human_dec == "approved"
            or verdict in ["passa", "passa_com_calibracao_v4", "revisar"]
            or c.get("category") in ["passa", "revisar"]
        )

        if is_eligible:
            c["human_decision"] = human_dec
            studio_list.append(c)

    return studio_list


def get_proxy_manifest_path(job_dir: Path) -> Path:
    return work(job_dir, "proxies") / "proxies_manifest.json"


def load_proxy_manifest(job_dir: Path) -> List[Dict[str, Any]]:
    manifest_path = get_proxy_manifest_path(job_dir)
    if manifest_path.exists():
        with open(manifest_path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    return []


def save_proxy_manifest(job_dir: Path, manifest: List[Dict[str, Any]]) -> None:
    manifest_path = get_proxy_manifest_path(job_dir)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)


def generate_single_proxy(
    source_video: Path,
    out_file: Path,
    start_time: float,
    duration: float,
) -> float:
    """Gera um arquivo MP4 proxy leve usando FFmpeg com busca rápida."""
    out_file.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    cmd = [
        "ffmpeg", "-y",
        "-ss", str(round(start_time, 2)),
        "-t", str(round(duration, 2)),
        "-i", str(source_video),
        "-vf", "fps=30,scale=960:540,setpts=PTS-STARTPTS",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "22",
        "-c:a", "aac",
        "-b:a", "128k",
        "-avoid_negative_ts", "make_zero",
        "-movflags", "+faststart",
        str(out_file)
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg falhou ao gerar {out_file.name}: {res.stderr[-500:]}")
    return time.time() - t0


def ensure_proxy_for_candidate(
    job_dir: Path,
    source_video: Path,
    candidate: Dict[str, Any],
    requested_in: Optional[float] = None,
    requested_out: Optional[float] = None,
    headroom: float = DEFAULT_HEADROOM,
    public_dir: Path = Path("public"),
) -> Dict[str, Any]:
    """
    Garante que existe um proxy cobrindo a faixa necessária para o candidato.
    Se o proxy já existir e cobrir os pontos solicitados, reutiliza-o.
    Se faltar ou se os limites solicitados ultrapassarem a margem, gera/expande o proxy.
    """
    clip_id = candidate.get("id") or candidate.get("clip_id")
    in_resolved, out_resolved, _ = resolve_candidate_limits(candidate)
    in_pt = requested_in if requested_in is not None else in_resolved
    out_pt = requested_out if requested_out is not None else out_resolved

    proxies_dir = work(job_dir, "proxies")
    public_proxies_dir = public_dir / "proxies"
    proxies_dir.mkdir(parents=True, exist_ok=True)
    public_proxies_dir.mkdir(parents=True, exist_ok=True)

    manifest = load_proxy_manifest(job_dir)
    existing_entry = next((item for item in manifest if item["clip_id"] == clip_id), None)

    plan = load_canonical_plan(job_dir)
    if plan is not None:
        from hashlib import sha256

        source_stat = source_video.stat()
        identity = (str(job_dir.resolve()), str(source_video.resolve()), source_stat.st_size, source_stat.st_mtime_ns)
        namespace = sha256(json.dumps(identity).encode()).hexdigest()[:16]
        proxy_filename = f"{namespace}-{clip_id}-proxy.mp4"
    elif clip_id == "clip-01-culto-sem-ele":
        proxy_filename = "clip-01-proxy.mp4"
    elif clip_id == "clip-exp-12-tres-homens-lucas-9-v2":
        proxy_filename = "clip-exp-12-proxy.mp4"
    else:
        proxy_filename = f"{clip_id}-proxy.mp4"

    target_job_file = proxies_dir / proxy_filename
    target_public_file = public_proxies_dir / proxy_filename

    needed_headroom_start = max(0.0, in_pt - headroom)
    needed_headroom_end = out_pt + headroom
    if plan is not None:
        needed_headroom_end = min(needed_headroom_end, plan["source"]["duration_seconds"])
    needed_duration = needed_headroom_end - needed_headroom_start

    # Verificar se o arquivo existe e se a margem atual cobre o intervalo
    reusable = False
    if existing_entry and existing_entry.get("proxy_filename") == proxy_filename and target_job_file.exists():
        cur_start = existing_entry.get("headroom_start", 0.0)
        cur_end = existing_entry.get("headroom_end", 0.0)
        # Se os limites solicitados estiverem dentro da margem existente
        if in_pt >= cur_start and out_pt <= cur_end:
            reusable = True
            entry = existing_entry
            if (not target_public_file.exists()) or (target_public_file.stat().st_size != target_job_file.stat().st_size):
                shutil.copy2(target_job_file, target_public_file)

    if not reusable:
        print(f"[{clip_id}] Gerando/expandindo proxy: {needed_headroom_start:.2f}s até {needed_headroom_end:.2f}s ({needed_duration:.1f}s)...")
        elapsed = generate_single_proxy(source_video, target_job_file, needed_headroom_start, needed_duration)
        shutil.copy2(target_job_file, target_public_file)

        file_size = target_job_file.stat().st_size
        entry = {
            "clip_id": clip_id,
            "title": candidate.get("theme_title", candidate.get("title", clip_id)),
            "nominal_start": in_pt,
            "nominal_end": out_pt,
            "nominal_duration": round(out_pt - in_pt, 2),
            "headroom_start": round(needed_headroom_start, 2),
            "headroom_end": round(needed_headroom_end, 2),
            "headroom_duration": round(needed_duration, 2),
            "proxy_filename": proxy_filename,
            "relative_url": f"proxies/{proxy_filename}",
            "file_size_bytes": file_size,
            "generation_seconds": round(elapsed, 2),
        }

        # Atualizar manifesto
        manifest = [item for item in manifest if item["clip_id"] != clip_id]
        manifest.append(entry)
        save_proxy_manifest(job_dir, manifest)
        print(f"[{clip_id}] Proxy pronto ({file_size / (1024*1024):.2f} MB em {elapsed:.1f}s)")
    else:
        # Garantir que public_dir está sincronizado
        if (not target_public_file.exists()) or (target_public_file.stat().st_size != target_job_file.stat().st_size):
            shutil.copy2(target_job_file, target_public_file)
        entry = existing_entry

    return entry


def export_subtitles_for_candidates(
    job_dir: Path,
    candidates: List[Dict[str, Any]],
    remotion_dir: Path = Path("remotion"),
) -> None:
    """Extrai trechos da transcrição com timestamps para cada corte."""
    transcript_file = job_dir / "transcript.json"
    if not transcript_file.exists():
        raise FileNotFoundError(f"Transcrição não encontrada em {transcript_file}")

    with open(transcript_file, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    segments = data.get("segments", [])

    subs_dir = remotion_dir / "subtitles"
    subs_dir.mkdir(parents=True, exist_ok=True)
    manifest = load_proxy_manifest(job_dir)
    manifest_map = {m["clip_id"]: m for m in manifest}

    exported_ids = []

    for c in candidates:
        clip_id = c.get("id") or c.get("clip_id")
        in_resolved, out_resolved, _ = resolve_candidate_limits(c)
        p_info = manifest_map.get(clip_id)
        if p_info:
            c_start = p_info["headroom_start"]
            c_end = p_info["headroom_end"]
        else:
            c_start = max(0.0, in_resolved - DEFAULT_HEADROOM)
            c_end = out_resolved + DEFAULT_HEADROOM

        matched = []
        for s in segments:
            if s["source_end"] >= c_start and s["source_start"] <= c_end:
                words_filtered = []
                for w in s.get("words", []):
                    w_start = w.get("source_start", w.get("start"))
                    w_end = w.get("source_end", w.get("end"))
                    words_filtered.append({
                        "word": w["word"].strip(),
                        "start": round(w_start, 3),
                        "end": round(w_end, 3),
                        "probability": round(w.get("probability", 1.0), 3)
                    })
                matched.append({
                    "id": s["id"],
                    "start": round(s["source_start"], 3),
                    "end": round(s["source_end"], 3),
                    "text": s["text"].strip(),
                    "words": words_filtered
                })

        out_json = subs_dir / f"{clip_id}-subtitles.json"
        with open(out_json, "w", encoding="utf-8") as f:
            json.dump(matched, f, indent=2, ensure_ascii=False)
        exported_ids.append(clip_id)

    # Gerar índice de legendas TypeScript (remotion/subtitles/index.ts)
    index_ts = subs_dir / "index.ts"
    lines = [
        "import { SubtitleSegment } from '../types';",
        ""
    ]
    for cid in exported_ids:
        var_name = "subs_" + cid.replace("-", "_")
        lines.append(f"import {var_name} from './{cid}-subtitles.json';")

    lines.append("")
    lines.append("export const allSubtitlesMap: Record<string, SubtitleSegment[]> = {")
    for cid in exported_ids:
        var_name = "subs_" + cid.replace("-", "_")
        lines.append(f"  '{cid}': {var_name} as SubtitleSegment[],")
    lines.append("};")
    lines.append("")

    with open(index_ts, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print(f"Legendas sincronizadas exportadas para {len(exported_ids)} cortes em {subs_dir}")


def get_sanitized_speaker_scenes(
    job_dir: Path,
    clip_id: str,
    nominal_start: float,
    nominal_end: float,
) -> List[Dict[str, Any]]:
    """Carrega intervalos ASD contíguos de active_speaker_timeline_v2.json sem micro-lacunas."""
    asd_file = job_dir / "active_speaker_timeline_v2.json"
    if asd_file.exists():
        try:
            with open(asd_file, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            clip_data = data.get("clips_timeline", {}).get(clip_id, {})
            raw_intervals = clip_data.get("intervals", [])
            if raw_intervals:
                scenes: List[Dict[str, Any]] = []
                for i, it in enumerate(raw_intervals):
                    st = nominal_start if i == 0 else scenes[-1]["endSeconds"]
                    et = nominal_end if i == len(raw_intervals) - 1 else it["end_seconds"]
                    if et <= st:
                        continue
                    scenes.append({
                        "startSeconds": round(st, 3),
                        "endSeconds": round(et, 3),
                        "speaker": it["speaker"] if it["speaker"] in {"host", "guest"} else "wide",
                        "cameraX": it["camera_x"],
                        "confidence": round(it.get("confidence", 0.95), 2),
                        "label": f"{it['speaker'].title()} (camX: {it['camera_x']}px)",
                    })
                if scenes:
                    scenes[0]["startSeconds"] = nominal_start
                    scenes[-1]["endSeconds"] = nominal_end
                    return scenes
        except Exception:
            pass
    return [{
        "startSeconds": nominal_start,
        "endSeconds": nominal_end,
        "speaker": "wide",
        "cameraX": 960.0,
        "confidence": 0.0,
        "label": "Plano geral",
    }]


def generate_remotion_root_file(
    job_dir: Path,
    candidates: List[Dict[str, Any]],
    remotion_dir: Path = Path("remotion"),
) -> None:
    """Gera o arquivo Root.tsx com todas as composições elegíveis registradas."""
    canonical = load_canonical_plan(job_dir) is not None
    manifest = load_proxy_manifest(job_dir)
    manifest_map = {m["clip_id"]: m for m in manifest}

    root_file = remotion_dir / "Root.tsx"

    if root_file.exists() and "<CuiudoReview />" in root_file.read_text(encoding="utf-8"):
        raise ValueError("O Studio contém composições de revisão preparadas; preserve-as antes de regenerar o Root.tsx.")

    # A regeneração não pode apagar as faixas editáveis nem trocá-las por
    # versões recalculadas a partir do plano. Os arquivos individuais são
    # mantidos pelo trim_review e nunca são reescritos aqui.
    trim_index = remotion_dir / "trim-edits" / job_dir.name / "index.tsx"

    gallery = "      <HookModelsGallery />"
    for clip in candidates:
        edit = clip.get("presentation", {}).get("editStyle")
        proxy = manifest_map.get(clip.get("id"))
        if not edit or not proxy:
            continue
        length = round((clip["source_end_seconds"]-clip["source_start_seconds"])*30)
        if length < 160:
            continue
        origin = min(length-160, max(0, edit["cues"][0]["startFrame"]-15))
        cues = [dict(cue, startFrame=max(0,cue["startFrame"]-origin), endFrame=min(160,cue["endFrame"]-origin))
                for cue in edit["cues"] if cue["endFrame"] > origin and cue["startFrame"] < origin+160]
        example = {"videoSrc": proxy["relative_url"], "cues": cues,
                   "trimBefore": round((clip["source_start_seconds"]-proxy["headroom_start"])*30)+origin}
        gallery = "      <HookModelsGallery example={" + json.dumps(example) + "} />"
        break

    caption_gallery = "      <CaptionGallery />"
    preferred_caption_clips = sorted(
        candidates,
        key=lambda cl: (
            bool(cl.get("presentation", {}).get("emphasisWords")),
            bool(cl.get("presentation", {}).get("captionPreset")),
        ),
        reverse=True,
    )
    for clip in preferred_caption_clips:
        cid_ex = clip.get("id") or clip.get("clip_id")
        proxy = manifest_map.get(cid_ex)
        if not proxy:
            continue
        in_ex, out_ex, _ = resolve_candidate_limits(clip)
        pres_ex = clip.get("presentation", {})
        raw_src = proxy.get("relative_url", f"proxies/{cid_ex}-proxy.mp4")
        video_ex = "proxies/" + raw_src.split("proxies/")[-1] if "proxies/" in raw_src else raw_src
        caption_example = {
            "clipId": cid_ex,
            "videoSrc": video_ex,
            "proxyHeadroomStart": proxy.get("headroom_start", max(0.0, in_ex - DEFAULT_HEADROOM)),
            "proxyHeadroomEnd": proxy.get("headroom_end", out_ex + DEFAULT_HEADROOM),
            "inPointSeconds": in_ex,
            "outPointSeconds": out_ex,
            **{
                k: pres_ex[k]
                for k in ("staticCameraX", "openingHook", "editStyle", "captionConfig", "emphasisWords")
                if k in pres_ex
            },
        }
        caption_gallery = "      <CaptionGallery example={" + json.dumps(caption_example) + "} />"
        break

    lines = [
        "import React from 'react';",
        "import { Composition, Folder } from 'remotion';",
        "import { ClipReviewComposition } from './ClipReviewComposition';",
        "import { PodcastTwoPersonComposition } from './PodcastTwoPersonComposition';",
        "import { PodcastFixedIndividualComposition } from './PodcastFixedIndividualComposition';",
        "import { PodcastActiveSpeakerComposition } from './PodcastActiveSpeakerComposition';",
        "import { PodcastAdaptiveComposition } from './PodcastAdaptiveComposition';",
        "import { ShortformComposition } from './shortform/ShortformComposition';",
        "import { LongformComposition } from './longform/LongformComposition';",
        "import { ClipReviewProps, ClipReviewPropsSchema, PodcastTwoPersonPropsSchema, PodcastFixedIndividualPropsSchema, PodcastActiveSpeakerPropsSchema, PodcastAdaptivePropsSchema } from './types';",
        "import { ShortformPropsSchema } from './shortform/types';",
        "import { LongformPropsSchema } from './longform/types';",
        "import { CAPTION_PRESET } from './styles/captionPreset';",
        "import { HookModelsGallery } from './HookModelsGallery';",
        "import { CaptionGallery } from './CaptionGallery';",
        "",
        "export const RemotionRoot: React.FC = () => {",
        "  return (",
        "    <>",
        gallery,
        caption_gallery,
        "      <Folder name=\"Cortes-Editorial-16x9\">"
    ]
    if trim_index.exists():
        lines.insert(0, f'import {{TrimReviewCompositions}} from "./trim-edits/{job_dir.name}/index";')

    for c in candidates:
        cid = c.get("id") or c.get("clip_id")
        in_sec, out_sec, _ = resolve_candidate_limits(c)
        presentation_169 = c.get("presentation", {}) if canonical else {}
        extra_169 = [
            f"            {k}: {json.dumps(presentation_169[k])},"
            for k in ("captionPreset", "captionConfig", "emphasisWords")
            if k in presentation_169
        ]
        p_info = manifest_map.get(cid, {})
        raw_video_src = p_info.get("relative_url", f"proxies/{cid}-proxy.mp4")
        video_src = "proxies/" + raw_video_src.split("proxies/")[-1] if "proxies/" in raw_video_src else raw_video_src
        h_start = p_info.get("headroom_start", max(0.0, in_sec - DEFAULT_HEADROOM))
        h_end = p_info.get("headroom_end", out_sec + DEFAULT_HEADROOM)

        lines.extend([
            f"        <Composition",
            f"          id=\"{cid}\"",
            f"          component={{ClipReviewComposition}}",
            f"          fps={{30}}",
            f"          width={{1280}}",
            f"          height={{720}}",
            f"          schema={{ClipReviewPropsSchema}}",
            f"          defaultProps={{{{",
            f"            clipId: \"{cid}\",",
            f"            title: {json.dumps(c.get('theme_title', c.get('title', cid)))},",
            f"            theme: {json.dumps(c.get('core_argument', c.get('theme', '')))},",
            f"            version: {c.get('version', 4)},",
            f"            adjudicatedVerdict: {json.dumps(c.get('adjudicated_verdict', 'passa'))},",
            f"            videoSrc: \"{video_src}\",",
            f"            proxyHeadroomStart: {h_start},",
            f"            proxyHeadroomEnd: {h_end},",
            f"            inPointSeconds: {in_sec},",
            f"            outPointSeconds: {out_sec},",
            f"            showSubtitles: true,",
            f"            subtitleFontSize: CAPTION_PRESET.layout.landscape.defaultFontSize,",
            f"            showHud: true,",
            f"            aspectRatio: \"16:9\",",
            f"            originalNominalStart: {in_sec},",
            f"            originalNominalEnd: {out_sec},",
            f"            humanDecision: \"{c.get('human_decision', 'pending')}\",",
            *extra_169,
            f"          }}}}",
            f"          calculateMetadata={{async ({{ props }}) => ({{",
            f"            durationInFrames: Math.max(30, Math.round((props.outPointSeconds - props.inPointSeconds) * 30)),",
            f"          }})}}",
            f"        />",
            ""
        ])

    lines.extend([
        "      </Folder>",
        "",
        "      <Folder name=\"Cortes-Vertical-9x16\">"
    ])

    for c in candidates:
        cid = c.get("id") or c.get("clip_id")
        in_sec, out_sec, _ = resolve_candidate_limits(c)
        presentation = c.get("presentation", {}) if canonical else {}
        show_subtitles = presentation.get("showSubtitles", True)
        subtitle_font_size = presentation.get("subtitleFontSize")
        subtitle_font_size_ts = (
            json.dumps(subtitle_font_size)
            if subtitle_font_size is not None
            else "CAPTION_PRESET.layout.vertical.defaultFontSize"
        )
        visual_props = {
            key: value
            for key, value in presentation.items()
            if key not in {"assets_sha256", "showSubtitles", "subtitleFontSize"}
        }
        public_root = remotion_dir.parent / "public"
        sfx_wav = work(job_dir, "sfx") / f"{cid}.wav"
        if sfx_wav.is_file():
            dst_sfx = public_root / "sfx" / f"{cid}.wav"
            dst_sfx.parent.mkdir(parents=True, exist_ok=True)
            if not dst_sfx.is_file() or dst_sfx.stat().st_size != sfx_wav.stat().st_size:
                shutil.copy2(sfx_wav, dst_sfx)
            visual_props["sfxSrc"] = f"sfx/{cid}.wav"
        from .matting import load_matting_overlays
        matte_rows = [
            ov for ov in load_matting_overlays(job_dir, cid, int(c.get("version", 1)))
            if not ov.get("fallback") and ov.get("matteSrc") and (job_dir / ov["matteSrc"]).is_file()
        ]
        if matte_rows:
            for ov in matte_rows:
                dst_mov = public_root / ov["matteSrc"]
                dst_mov.parent.mkdir(parents=True, exist_ok=True)
                src_mov = job_dir / ov["matteSrc"]
                if not dst_mov.is_file() or dst_mov.stat().st_size != src_mov.stat().st_size:
                    shutil.copy2(src_mov, dst_mov)
            visual_props["mattingOverlays"] = matte_rows
        if canonical:
            if visual_props.get("openingHook"):
                visual_props.setdefault("coverFrame", 0)
            visual_props["containSource"] = not ({"staticCameraX", "scenes"} & visual_props.keys())
        else:
            visual_props["staticCameraX"] = 955.0
        scenes = visual_props.get("scenes", [])
        if scenes:
            end_frame = 0
            for scene in scenes:
                if scene["startFrame"] != end_frame or scene["endFrame"] <= end_frame:
                    raise ValueError(f"{cid}: os planos devem cobrir o corte em ordem, sem lacunas.")
                end_frame = scene["endFrame"]
            if end_frame != max(1, int((out_sec - in_sec) * 30 + 0.5)):
                raise ValueError(f"{cid}: os planos não cobrem a duração do corte.")
        p_info = manifest_map.get(cid, {})
        raw_video_src = p_info.get("relative_url", f"proxies/{cid}-proxy.mp4")
        video_src = "proxies/" + raw_video_src.split("proxies/")[-1] if "proxies/" in raw_video_src else raw_video_src
        h_start = p_info.get("headroom_start", max(0.0, in_sec - DEFAULT_HEADROOM))
        h_end = p_info.get("headroom_end", out_sec + DEFAULT_HEADROOM)

        lines.extend([
            f"        <Composition",
            f"          id=\"{cid}-vertical\"",
            f"          component={{ClipReviewComposition}}",
            f"          fps={{30}}",
            f"          width={{1080}}",
            f"          height={{1920}}",
            f"          schema={{ClipReviewPropsSchema}}",
            f"          defaultProps={{{{",
            f"            clipId: \"{cid}\",",
            f"            title: {json.dumps(c.get('theme_title', c.get('title', cid)))},",
            f"            theme: {json.dumps(c.get('core_argument', c.get('theme', '')))},",
            f"            version: {c.get('version', 4)},",
            f"            adjudicatedVerdict: {json.dumps(c.get('adjudicated_verdict', 'passa'))},",
            f"            videoSrc: \"{video_src}\",",
            f"            proxyHeadroomStart: {h_start},",
            f"            proxyHeadroomEnd: {h_end},",
            f"            inPointSeconds: {in_sec},",
            f"            outPointSeconds: {out_sec},",
            f"            showSubtitles: {json.dumps(show_subtitles)},",
            f"            subtitleFontSize: {subtitle_font_size_ts},",
            f"            showHud: {json.dumps(not canonical)},",
            f"            aspectRatio: \"9:16\",",
            f"            originalNominalStart: {in_sec},",
            f"            originalNominalEnd: {out_sec},",
            f"            humanDecision: \"{c.get('human_decision', 'pending')}\",",
            f"            ...{json.dumps(visual_props)},",
            f"          }}}}",
            f"          calculateMetadata={{async ({{ props }}) => ({{",
            f"            durationInFrames: Math.max({1 if canonical else 30}, Math.round((props.outPointSeconds - props.inPointSeconds) * 30)),",
            f"          }})}}",
            f"        />",
            ""
        ])

    if canonical:
        lines.extend([
            "      </Folder>",
            "",
            "      <Folder name=\"Previa-Vertical-Adaptativa\">",
        ])
        framing_plan_file = job_dir / "framing_plan_v2.json"
        framing_map = {}
        if framing_plan_file.exists():
            with framing_plan_file.open("r", encoding="utf-8-sig") as framing_stream:
                framing_data = json.load(framing_stream)
            framing_map = {
                entry["clip_id"]: entry
                for entry in framing_data.get("clips", [])
            }

        for c in candidates:
            cid = c.get("id") or c.get("clip_id")
            in_sec, out_sec, _ = resolve_candidate_limits(c)
            presentation = c.get("presentation", {})
            frame_plan = framing_map.get(cid)
            if not frame_plan or frame_plan.get("version") != c["version"] or not frame_plan.get("segments") or not presentation.get("openingHook"):
                continue
            from .production import adaptive_props
            props = adaptive_props(c, frame_plan["segments"])
            p_info = manifest_map.get(cid, {})
            raw_video_src = p_info.get("relative_url", f"proxies/{cid}-proxy.mp4")
            video_src = (
                "proxies/" + raw_video_src.split("proxies/")[-1]
                if "proxies/" in raw_video_src
                else raw_video_src
            )
            h_start = p_info.get("headroom_start", max(0.0, in_sec - DEFAULT_HEADROOM))
            h_end = p_info.get("headroom_end", out_sec + DEFAULT_HEADROOM)
            props.update(videoSrc=video_src, proxyHeadroomStart=h_start, proxyHeadroomEnd=h_end)
            public_root = remotion_dir.parent / "public"
            sfx_wav = work(job_dir, "sfx") / f"{cid}.wav"
            if sfx_wav.is_file():
                dst_sfx = public_root / "sfx" / f"{cid}.wav"
                dst_sfx.parent.mkdir(parents=True, exist_ok=True)
                if not dst_sfx.is_file() or dst_sfx.stat().st_size != sfx_wav.stat().st_size:
                    shutil.copy2(sfx_wav, dst_sfx)
                props["sfxSrc"] = f"sfx/{cid}.wav"
            from .matting import load_matting_overlays
            matte_rows = [
                ov for ov in load_matting_overlays(job_dir, cid, int(c.get("version", 1)))
                if not ov.get("fallback") and ov.get("matteSrc") and (job_dir / ov["matteSrc"]).is_file()
            ]
            if matte_rows:
                for ov in matte_rows:
                    dst_mov = public_root / ov["matteSrc"]
                    dst_mov.parent.mkdir(parents=True, exist_ok=True)
                    src_mov = job_dir / ov["matteSrc"]
                    if not dst_mov.is_file() or dst_mov.stat().st_size != src_mov.stat().st_size:
                        shutil.copy2(src_mov, dst_mov)
                props["mattingOverlays"] = matte_rows

            lines.extend([
                "        <Composition",
                f"          id=\"{cid}-preview-vertical\"",
                "          component={PodcastAdaptiveComposition}",
                "          fps={30}",
                "          width={1080}",
                "          height={1920}",
                "          schema={PodcastAdaptivePropsSchema}",
                "          defaultProps={" + json.dumps(props) + "}",
                "          calculateMetadata={async ({ props }) => ({",
                "            durationInFrames: Math.max(1, Math.round((props.outPointSeconds - props.inPointSeconds) * 30)),",
                "          })}",
                "        />",
                "",
            ])

        lines.append("      </Folder>")
        from .nle_session import build_shortform_props
        lines.extend([
            "",
            "      <Folder name=\"ClipForge-Shortform-9x16\">",
        ])
        public_root = remotion_dir.parent / "public"
        for c in candidates:
            cid = c.get("id") or c.get("clip_id")
            if not cid:
                continue
            e_props = build_shortform_props(job_dir, c, manifest_map, public_dir=public_root)
            lines.extend([
                "        <Composition",
                f"          id=\"{cid}-shortform-vertical\"",
                "          component={ShortformComposition}",
                "          fps={30}",
                "          width={1080}",
                "          height={1920}",
                "          schema={ShortformPropsSchema}",
                "          defaultProps={" + json.dumps(e_props) + "}",
                "          calculateMetadata={async ({ props }) => ({",
                "            durationInFrames: Math.max(1, Math.round((props.outPointSeconds - props.inPointSeconds) * 30)),",
                "          })}",
                "        />",
                "",
            ])
        lines.extend([
            "      </Folder>",
            "",
            "      <Folder name=\"ClipForge-Longform-16x9\">",
            "        <Composition",
            "          id=\"ClipForge-Longform-16x9\"",
            "          component={LongformComposition}",
            "          fps={30}",
            "          width={1920}",
            "          height={1080}",
            "          schema={LongformPropsSchema}",
            "          defaultProps={{ videoSrc: \"cut.mp4\", width: 1920, height: 1080, fps: 30, durationSec: 15, editData: {} }}",
            "          calculateMetadata={async ({ props }) => ({",
            "            durationInFrames: Math.max(1, Math.round((props.durationSec || 15) * (props.fps || 30))),",
            "            fps: props.fps || 30,",
            "            width: props.width || 1920,",
            "            height: props.height || 1080,",
            "          })}",
            "        />",
            "      </Folder>",
        ])
        if trim_index.exists():
            lines.append("      <TrimReviewCompositions />")
        lines.extend(["    </>", "  );", "};", ""])
        root_file.write_text("\n".join(lines), encoding="utf-8")
        return

    lines.extend([
        "      </Folder>",
        "",
        "      <Folder name=\"Pilotos-Enquadramento-Podcast\">",
        "        {/* Piloto 1: Modo A - Duas Pessoas (Convidada Topo, Host Base, Legendas Centro) */}",
        "        <Composition",
        "          id=\"piloto-01-modo-a-duas-pessoas\"",
        "          component={PodcastTwoPersonComposition}",
        "          fps={30}",
        "          width={1080}",
        "          height={1920}",
        "          schema={PodcastTwoPersonPropsSchema}",
        "          defaultProps={{",
        "            clipId: \"clip-01-cofrinho-da-saude\",",
        "            title: \"Piloto 1 (Modo A) - Podcast 2 Pessoas (Plano Aberto Cofrinho da Saúde)\",",
        "            theme: \"Composição vertical com convidada no topo e host na base a partir de plano aberto no mesmo instante\",",
        "            version: 1,",
        "            adjudicatedVerdict: \"passa\",",
        "            videoSrc: \"proxies/clip-01-cofrinho-da-saude-proxy.mp4\",",
        "            proxyHeadroomStart: 217.92,",
        "            proxyHeadroomEnd: 327.9,",
        "            inPointSeconds: 254.50,",
        "            outPointSeconds: 274.00,",
        "            showSubtitles: true,",
        "            subtitleFontSize: 28,",
        "            showHud: true,",
        "            aspectRatio: \"9:16\",",
        "            originalNominalStart: 254.50,",
        "            originalNominalEnd: 274.00,",
        "            humanDecision: \"pending\",",
        "            guestCenterOriginalX: 1530.0,",
        "            hostCenterOriginalX: 340.0,",
        "          }}",
        "          calculateMetadata={async ({ props }) => ({",
        "            durationInFrames: Math.max(30, Math.round((props.outPointSeconds - props.inPointSeconds) * 30)),",
        "          })}",
        "        />",
        "",
        "        {/* Piloto 2: Modo B - Plano Individual Fixo da Convidada (com Lead Room invertido: cameraX = 955.0) */}",
        "        <Composition",
        "          id=\"piloto-02-modo-b-convidada-fixa\"",
        "          component={PodcastFixedIndividualComposition}",
        "          fps={30}",
        "          width={1080}",
        "          height={1920}",
        "          schema={PodcastFixedIndividualPropsSchema}",
        "          defaultProps={{",
        "            clipId: \"clip-02-checkup-direcionado\",",
        "            title: \"Piloto 2 (Modo B) - Convidada Fixa com Lead Room (Check-up Direcionado)\",",
        "            theme: \"Enquadramento estático fixo da Dra. Bruna com espaço visual à esquerda na direção do olhar e zero pan\",",
        "            version: 1,",
        "            adjudicatedVerdict: \"passa\",",
        "            videoSrc: \"proxies/clip-02-checkup-direcionado-proxy.mp4\",",
        "            proxyHeadroomStart: 374.70,",
        "            proxyHeadroomEnd: 475.0,",
        "            inPointSeconds: 410.45,",
        "            outPointSeconds: 442.25,",
        "            showSubtitles: true,",
        "            subtitleFontSize: CAPTION_PRESET.layout.vertical.defaultFontSize,",
        "            showHud: true,",
        "            aspectRatio: \"9:16\",",
        "            originalNominalStart: 410.45,",
        "            originalNominalEnd: 442.25,",
        "            humanDecision: \"pending\",",
        "            staticCameraX: 955.0, // Invertido: 815 + 140 = 955px (rosto deslocado no sentido correto)",
        "          }}",
        "          calculateMetadata={async ({ props }) => ({",
        "            durationInFrames: Math.max(30, Math.round((props.outPointSeconds - props.inPointSeconds) * 30)),",
        "          })}",
        "        />",
        "",
        "        {/* Piloto 3: Modo B - Transição Real de Câmera (Corte Seco entre Host e Convidada com cameraX = 955.0) */}",
        "        <Composition",
        "          id=\"piloto-03-modo-b-transicao-camera\"",
        "          component={PodcastFixedIndividualComposition}",
        "          fps={30}",
        "          width={1080}",
        "          height={1920}",
        "          schema={PodcastFixedIndividualPropsSchema}",
        "          defaultProps={{",
        "            clipId: \"clip-02-checkup-direcionado\",",
        "            title: \"Piloto 3 (Modo B) - Transição Real de Câmera (Host Pergunta / Convidada Responde)\",",
        "            theme: \"Cortes secos instantâneos no frame exato de mudança de cena física do switcher\",",
        "            version: 2,",
        "            adjudicatedVerdict: \"passa\",",
        "            videoSrc: \"proxies/clip-02-checkup-direcionado-proxy.mp4\",",
        "            proxyHeadroomStart: 374.70,",
        "            proxyHeadroomEnd: 490.0,",
        "            inPointSeconds: 442.00,",
        "            outPointSeconds: 486.00,",
        "            showSubtitles: true,",
        "            subtitleFontSize: CAPTION_PRESET.layout.vertical.defaultFontSize,",
        "            showHud: true,",
        "            aspectRatio: \"9:16\",",
        "            originalNominalStart: 442.00,",
        "            originalNominalEnd: 486.00,",
        "            humanDecision: \"pending\",",
        "            staticCameraX: 955.0,",
        "            scenes: [",
        "              {",
        "                startFrame: 0,",
        "                endFrame: 60,",
        "                startSeconds: 442.000,",
        "                endSeconds: 444.000,",
        "                cameraX: 955.0,",
        "                label: \"Convidada Fechamento (Plano Fechado)\"",
        "              },",
        "              {",
        "                startFrame: 60,",
        "                endFrame: 1221,",
        "                startSeconds: 444.000,",
        "                endSeconds: 482.720,",
        "                cameraX: 340.0,",
        "                label: \"Host Pergunta (Plano Geral da Mesa)\"",
        "              },",
        "              {",
        "                startFrame: 1221,",
        "                endFrame: 1320,",
        "                startSeconds: 482.720,",
        "                endSeconds: 486.000,",
        "                cameraX: 955.0,",
        "                label: \"Convidada Resposta (Plano Fechado)\"",
        "              }",
        "            ]",
        "          }}",
        "          calculateMetadata={async ({ props }) => ({",
        "            durationInFrames: Math.max(30, Math.round((props.outPointSeconds - props.inPointSeconds) * 30)),",
        "          })}",
        "        />",
        "        {/* Piloto 4: Modo C - Active Speaker Detection (Falante no Topo + Plano Geral 16:9 na Base) */}",
        "        <Composition",
        "          id=\"piloto-04-modo-c-active-speaker\"",
        "          component={PodcastActiveSpeakerComposition}",
        "          fps={30}",
        "          width={1080}",
        "          height={1920}",
        "          schema={PodcastActiveSpeakerPropsSchema}",
        "          defaultProps={{",
        "            clipId: \"clip-02-checkup-direcionado\",",
        "            title: \"Piloto 4 (Modo C) - Active Speaker (Host Pergunta / Convidada Responde + Geral Base)\",",
        "            theme: \"Composição vertical com falante ativo ampliado no topo (~68%) e plano geral 16:9 contínuo na base (~32%)\",",
        "            version: 1,",
        "            adjudicatedVerdict: \"passa\",",
        "            videoSrc: \"proxies/clip-02-checkup-direcionado-proxy.mp4\",",
        "            proxyHeadroomStart: 375.45,",
        "            proxyHeadroomEnd: 525.0,",
        "            inPointSeconds: 444.00,",
        "            outPointSeconds: 482.72,",
        "            showSubtitles: true,",
        "            subtitleFontSize: CAPTION_PRESET.layout.vertical.defaultFontSize,",
        "            showHud: true,",
        "            aspectRatio: \"9:16\",",
        "            originalNominalStart: 444.00,",
        "            originalNominalEnd: 482.72,",
        "            humanDecision: \"pending\",",
        "            guestCameraX: 340.0,",
        "            hostCameraX: 1580.0,",
        "            topHeightPercent: 0.6833,",
        "            bottomHeightPercent: 0.3167,",
        "            speakerScenes: [",
        "              {",
        "                startSeconds: 444.000,",
        "                endSeconds: 451.840,",
        "                startFrame: 0,",
        "                endFrame: 235,",
        "                speaker: \"host\",",
        "                cameraX: 1580.0,",
        "                confidence: 0.94,",
        "                label: \"Alexander Pergunta (Host)\"",
        "              },",
        "              {",
        "                startSeconds: 451.840,",
        "                endSeconds: 482.720,",
        "                startFrame: 235,",
        "                endFrame: 1162,",
        "                speaker: \"guest\",",
        "                cameraX: 340.0,",
        "                confidence: 0.98,",
        "                label: \"Dra. Bruna Responde (Convidada)\"",
        "              }",
        "            ]",
        "          }}",
        "          calculateMetadata={async ({ props }) => ({",
        "            durationInFrames: Math.max(30, Math.round((props.outPointSeconds - props.inPointSeconds) * 30)),",
        "          })}",
        "        />",
        "      </Folder>",
        "",
        "      <Folder name=\"Review-Final-9x16\">"
    ])

    for c in [cand for cand in candidates if cand.get("human_decision") == "approved"]:
        cid = c.get("id") or c.get("clip_id")
        in_sec, out_sec, _ = resolve_candidate_limits(c)
        master_file = Path("public/masters") / f"{cid}-master.mp4"
        if master_file.exists():
            final_src = f"masters/{cid}-master.mp4"
            final_h_start = in_sec
            final_h_end = out_sec
        else:
            p_info = manifest_map.get(cid, {})
            raw_video_src = p_info.get("relative_url", f"proxies/{cid}-proxy.mp4")
            final_src = "proxies/" + raw_video_src.split("proxies/")[-1] if "proxies/" in raw_video_src else raw_video_src
            final_h_start = p_info.get("headroom_start", max(0.0, in_sec - DEFAULT_HEADROOM))
            final_h_end = p_info.get("headroom_end", out_sec + DEFAULT_HEADROOM)

        lines.extend([
            f"        <Composition",
            f"          id=\"{cid}-final\"",
            f"          component={{ClipReviewComposition}}",
            f"          fps={{30}}",
            f"          width={{1080}}",
            f"          height={{1920}}",
            f"          schema={{ClipReviewPropsSchema}}",
            f"          defaultProps={{{{",
            f"            clipId: \"{cid}\",",
            f"            title: {json.dumps(c.get('theme_title', c.get('title', cid)))},",
            f"            theme: {json.dumps(c.get('core_argument', c.get('theme', '')))},",
            f"            version: {c.get('version', 3)},",
            f"            adjudicatedVerdict: \"passa\",",
            f"            videoSrc: \"{final_src}\",",
            f"            proxyHeadroomStart: {final_h_start},",
            f"            proxyHeadroomEnd: {final_h_end},",
            f"            inPointSeconds: {in_sec},",
            f"            outPointSeconds: {out_sec},",
            f"            showSubtitles: true,",
            f"            subtitleFontSize: CAPTION_PRESET.layout.vertical.defaultFontSize,",
            f"            showHud: false,",
            f"            aspectRatio: \"9:16\",",
            f"            originalNominalStart: {in_sec},",
            f"            originalNominalEnd: {out_sec},",
            f"            humanDecision: \"approved\",",
            f"            staticCameraX: 955.0,",
            f"          }}}}",
            f"          calculateMetadata={{async ({{ props }}) => ({{",
            f"            durationInFrames: Math.max(30, Math.round((props.outPointSeconds - props.inPointSeconds) * 30)),",
            f"          }})}}",
            f"        />",
            ""
        ])

    lines.extend([
        "      </Folder>",
        "",
        "      <Folder name=\"Producao-Final-Modo-C\">"
    ])

    for c in candidates:
        cid = c.get("id") or c.get("clip_id")
        in_sec, out_sec, _ = resolve_candidate_limits(c)
        presentation = c.get("presentation", {}) if canonical else {}
        final_show_subtitles = presentation.get("showSubtitles", True)
        final_subtitle_font_size = presentation.get("subtitleFontSize")
        final_subtitle_font_size_ts = (
            json.dumps(final_subtitle_font_size)
            if final_subtitle_font_size is not None
            else "CAPTION_PRESET.layout.vertical.defaultFontSize"
        )
        extra_final = [
            f"            {k}: {json.dumps(presentation[k])},"
            for k in ("openingHook", "coverFrame", "editStyle", "captionPreset", "captionConfig", "emphasisWords")
            if k in presentation
        ]
        p_info = manifest_map.get(cid, {})
        raw_video_src = p_info.get("relative_url", f"proxies/{cid}-proxy.mp4")
        video_src = "proxies/" + raw_video_src.split("proxies/")[-1] if "proxies/" in raw_video_src else raw_video_src
        h_start = p_info.get("headroom_start", max(0.0, in_sec - DEFAULT_HEADROOM))
        h_end = p_info.get("headroom_end", out_sec + DEFAULT_HEADROOM)
        scenes = get_sanitized_speaker_scenes(job_dir, cid, in_sec, out_sec)

        lines.extend([
            f"        <Composition",
            f"          id=\"{cid}-final-v1\"",
            f"          component={{PodcastActiveSpeakerComposition}}",
            f"          fps={{30}}",
            f"          width={{1080}}",
            f"          height={{1920}}",
            f"          schema={{PodcastActiveSpeakerPropsSchema}}",
            f"          defaultProps={{{{",
            f"            clipId: \"{cid}\",",
            f"            title: {json.dumps(c.get('theme_title', c.get('title', cid)))},",
            f"            theme: {json.dumps(c.get('core_argument', c.get('theme', '')))},",
            f"            version: {c.get('version', 4)},",
            f"            adjudicatedVerdict: \"passa\",",
            f"            videoSrc: \"{video_src}\",",
            f"            proxyHeadroomStart: {h_start},",
            f"            proxyHeadroomEnd: {h_end},",
            f"            inPointSeconds: {in_sec},",
            f"            outPointSeconds: {out_sec},",
            f"            showSubtitles: {json.dumps(final_show_subtitles)},",
            f"            subtitleFontSize: {final_subtitle_font_size_ts},",
            *extra_final,
            f"            showHud: false,",
            f"            aspectRatio: \"9:16\",",
            f"            originalNominalStart: {in_sec},",
            f"            originalNominalEnd: {out_sec},",
            f"            humanDecision: \"{c.get('human_decision', 'pending')}\",",
            f"            guestCameraX: 340.0,",
            f"            hostCameraX: 1580.0,",
            f"            topHeightPercent: 0.6833,",
            f"            bottomHeightPercent: 0.3167,",
            f"            speakerScenes: {json.dumps(scenes, indent=14)},",
            f"          }}}}",
            f"          calculateMetadata={{async ({{ props }}) => ({{",
            f"            durationInFrames: Math.max(30, Math.round((props.outPointSeconds - props.inPointSeconds) * 30)),",
            f"          }})}}",
            f"        />",
            ""
        ])

    lines.extend([
        "      </Folder>",
        "",
        "      <Folder name=\"Producao-Final-V2\">"
    ])

    framing_plan_v2_file = job_dir / "framing_plan_v2.json"
    framing_map_v2 = {}
    if framing_plan_v2_file.exists():
        with open(framing_plan_v2_file, "r", encoding="utf-8-sig") as f:
            fp_data = json.load(f)
            framing_map_v2 = {cl["clip_id"]: cl for cl in fp_data.get("clips", [])}

    for c in candidates:
        cid = c.get("id") or c.get("clip_id")
        in_sec, out_sec, _ = resolve_candidate_limits(c)
        p_info = manifest_map.get(cid, {})
        raw_video_src = p_info.get("relative_url", f"proxies/{cid}-proxy.mp4")
        video_src = "proxies/" + raw_video_src.split("proxies/")[-1] if "proxies/" in raw_video_src else raw_video_src
        h_start = p_info.get("headroom_start", max(0.0, in_sec - DEFAULT_HEADROOM))
        h_end = p_info.get("headroom_end", out_sec + DEFAULT_HEADROOM)
        segments_v2 = framing_map_v2.get(cid, {}).get("segments", [])
        presentation = c.get("presentation", {}) if canonical else {}
        adaptive_show_subtitles = presentation.get("showSubtitles", True)
        adaptive_subtitle_font_size = presentation.get("subtitleFontSize")
        adaptive_subtitle_font_size_ts = (
            json.dumps(adaptive_subtitle_font_size)
            if adaptive_subtitle_font_size is not None
            else "CAPTION_PRESET.layout.vertical.defaultFontSize"
        )
        extra_adaptive = [
            f"            {k}: {json.dumps(presentation[k])},"
            for k in ("openingHook", "coverFrame", "editStyle", "captionPreset", "captionConfig", "emphasisWords")
            if k in presentation
        ]
        dec = "approved" if cid in ["clip-06-testosterona-5000-risco-cardiaco", "clip-07-aromatase-gordura-estrogenio"] else "pending"

        lines.extend([
            f"        <Composition",
            f"          id=\"{cid}-final-v2\"",
            f"          component={{PodcastAdaptiveComposition}}",
            f"          fps={{30}}",
            f"          width={{1080}}",
            f"          height={{1920}}",
            f"          schema={{PodcastAdaptivePropsSchema}}",
            f"          defaultProps={{{{",
            f"            clipId: \"{cid}\",",
            f"            title: {json.dumps(c.get('theme_title', c.get('title', cid)))},",
            f"            theme: {json.dumps(c.get('core_argument', c.get('theme', '')))},",
            f"            version: {c.get('version', 4 if cid not in ['clip-06-testosterona-5000-risco-cardiaco', 'clip-07-aromatase-gordura-estrogenio'] else 3)},",
            f"            adjudicatedVerdict: \"passa\",",
            f"            videoSrc: \"{video_src}\",",
            f"            proxyHeadroomStart: {h_start},",
            f"            proxyHeadroomEnd: {h_end},",
            f"            inPointSeconds: {in_sec},",
            f"            outPointSeconds: {out_sec},",
            f"            showSubtitles: {json.dumps(adaptive_show_subtitles)},",
            f"            subtitleFontSize: {adaptive_subtitle_font_size_ts},",
            *extra_adaptive,
            f"            showHud: false,",
            f"            aspectRatio: \"9:16\",",
            f"            originalNominalStart: {in_sec},",
            f"            originalNominalEnd: {out_sec},",
            f"            humanDecision: \"{dec}\",",
            f"            guestCameraX: 955.0,",
            f"            wideGuestCameraX: 340.0,",
            f"            wideHostCameraX: 1580.0,",
            f"            wideCenterCameraX: 960.0,",
            f"            topHeightPercent: 0.6833,",
            f"            bottomHeightPercent: 0.3167,",
            f"            topCropScale: 1.45,",
            f"            topCropOffsetY: -110,",
            f"            segments: {json.dumps(segments_v2, indent=14)},",
            f"          }}}}",
            f"          calculateMetadata={{async ({{ props }}) => ({{",
            f"            durationInFrames: Math.max(30, Math.round((props.outPointSeconds - props.inPointSeconds) * 30)),",
            f"          }})}}",
            f"        />",
            ""
        ])

    lines.extend([
        "      </Folder>",
        "    </>",
        "  );",
        "};",
        ""
    ])

    with open(root_file, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print(f"Remotion Root gerado com {len(candidates)} candidatos e composições de produção final em {root_file}")


def validate_media_assets(
    job_dir: Path = DEFAULT_JOB_DIR,
    remotion_base_url: str = "http://localhost:3000",
    check_http: bool = True
) -> Dict[str, Any]:
    """
    Validação prévia obrigatória que verifica a integridade de todos os ativos de mídia
    necessários para o Remotion Studio antes de liberar a visualização:
      1. Existência física no diretório do job e em public/proxies/.
      2. Tamanho dos arquivos idêntico entre os diretórios (sincronização estrita).
      3. FFprobe: integridade de contêiner, streams h264 de vídeo e aac de áudio.
      4. Duração suficiente cobrindo in_point e out_point com margem.
      5. Resolução da URL estática (/static-<hash>/... ou /proxies/...).
      6. Resposta HTTP 200 via HEAD no servidor do Remotion Studio ativo.
    """
    candidates = get_passed_candidates(job_dir)
    manifest = load_proxy_manifest(job_dir)
    manifest_map = {m["clip_id"]: m for m in manifest}

    proxies_dir = work(job_dir, "proxies")
    public_proxies_dir = Path("public/proxies")

    static_hash_prefix = ""
    studio_online = False

    if check_http:
        try:
            req = urllib.request.Request(remotion_base_url, headers={"User-Agent": "ClipForge-Preflight"})
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                if resp.status == 200:
                    studio_online = True
                    html_content = resp.read().decode("utf-8", errors="ignore")
                    matches = re.findall(r"/static-[a-zA-Z0-9]+", html_content)
                    if matches:
                        static_hash_prefix = matches[0] + "/"
        except Exception:
            studio_online = False

    asset_reports = []
    errors = []
    if check_http and not studio_online:
        errors.append("Studio indisponível para checagem HTTP dos proxies.")

    for c in candidates:
        cid = c.get("id") or c.get("clip_id")
        in_pt, out_pt, dur = resolve_candidate_limits(c)

        p_info = manifest_map.get(cid, {})
        proxy_filename = p_info.get("proxy_filename", f"{cid}-proxy.mp4")

        job_file = proxies_dir / proxy_filename
        public_file = public_proxies_dir / proxy_filename

        item_errors = []

        # 1. Existência
        if not job_file.exists():
            item_errors.append(f"Arquivo ausente no diretório do job: {job_file}")
        if not public_file.exists():
            item_errors.append(f"Arquivo ausente no diretório público: {public_file}")

        # 2. Sincronismo de tamanho
        job_size = job_file.stat().st_size if job_file.exists() else 0
        public_size = public_file.stat().st_size if public_file.exists() else 0
        if job_file.exists() and public_file.exists() and job_size != public_size:
            item_errors.append(f"Divergência de tamanho entre job ({job_size}B) e public ({public_size}B)")

        # 3. FFprobe
        ff_duration = 0.0
        v_codec = None
        a_codec = None
        if job_file.exists():
            try:
                cmd = [
                    "ffprobe", "-v", "error",
                    "-show_entries", "format=duration,size:stream=codec_name,codec_type",
                    "-of", "json", str(job_file)
                ]
                res = subprocess.run(cmd, capture_output=True, text=True, check=True)
                probe_data = json.loads(res.stdout)
                ff_duration = float(probe_data.get("format", {}).get("duration", 0.0))
                for st in probe_data.get("streams", []):
                    if st.get("codec_type") == "video":
                        v_codec = st.get("codec_name")
                    elif st.get("codec_type") == "audio":
                        a_codec = st.get("codec_name")

                if v_codec != "h264":
                    item_errors.append(f"Codec de vídeo inválido ({v_codec}), esperado h264")
                if a_codec != "aac":
                    item_errors.append(f"Codec de áudio inválido ({a_codec}), esperado aac")
            except Exception as e:
                item_errors.append(f"Falha na inspeção FFprobe: {e}")

        # 4. Cobertura de duração
        proxy_start = p_info.get("headroom_start", 0.0)
        required_dur = out_pt - proxy_start
        if in_pt < proxy_start - 1 / 30:
            item_errors.append("O início do corte antecede o início do proxy.")
        if ff_duration < required_dur - 0.5:
            item_errors.append(f"Duração insuficiente no proxy ({ff_duration:.2f}s < necessário {required_dur:.2f}s)")

        # 5. HTTP 200 no Studio
        http_status = None
        if check_http and studio_online and public_file.exists():
            clean_prefix = static_hash_prefix.lstrip("/")
            test_url = f"{remotion_base_url}/{clean_prefix}proxies/{proxy_filename}"
            try:
                head_req = urllib.request.Request(test_url, method="HEAD", headers={"User-Agent": "ClipForge-Preflight"})
                with urllib.request.urlopen(head_req, timeout=3.0) as head_resp:
                    http_status = head_resp.status
                    size_header = head_resp.headers.get("Content-Length")
                    if head_resp.headers.get_content_type() == "text/html" or (size_header and int(size_header) != public_file.stat().st_size):
                        item_errors.append("O Studio serviu HTML ou outro arquivo na rota do proxy deste job.")
                    if http_status != 200:
                        item_errors.append(f"Resposta HTTP inesperada: {http_status} na URL {test_url}")
            except urllib.error.HTTPError as he:
                http_status = he.code
                item_errors.append(f"Erro HTTP {he.code} ao requisitar {test_url}")
            except Exception as ex:
                item_errors.append(f"Falha de conexão HTTP: {ex}")

        status = "PASSED" if not item_errors else "FAILED"
        if item_errors:
            errors.extend([f"[{cid}] {err}" for err in item_errors])

        asset_reports.append({
            "clip_id": cid,
            "status": status,
            "proxy_filename": proxy_filename,
            "file_size": job_size,
            "ffprobe_duration": round(ff_duration, 2),
            "video_codec": v_codec,
            "audio_codec": a_codec,
            "http_status": http_status,
            "errors": item_errors,
        })

    is_valid = len(errors) == 0
    report = {
        "valid": is_valid,
        "studio_online": studio_online,
        "static_hash_prefix": static_hash_prefix,
        "total_candidates": len(candidates),
        "passed_count": len([r for r in asset_reports if r["status"] == "PASSED"]),
        "failed_count": len([r for r in asset_reports if r["status"] == "FAILED"]),
        "errors": errors,
        "assets": asset_reports,
    }

    if not is_valid:
        print(f"ERRO DE PRÉ-VALIDAÇÃO DE ATIVOS: {len(errors)} falha(s) encontrada(s):")
        for err in errors:
            print(f"  - {err}")
    else:
        print(f"Pré-validação de ativos CONCLUÍDA COM SUCESSO: {len(candidates)}/{len(candidates)} proxies íntegros, sincronizados e validados com HTTP 200.")

    return report


def prepare_all(job_dir: Path, source_video: Optional[Path] = None) -> None:
    """Prepara todos os candidatos 'passa' para o Studio."""
    resolved_video = resolve_source_video(job_dir, source_video)
    candidates = get_passed_candidates(job_dir)
    print(f"Carregados {len(candidates)} candidatos aprovados do catálogo. Fonte: {resolved_video}")

    for c in candidates:
        ensure_proxy_for_candidate(job_dir, resolved_video, c)

    export_subtitles_for_candidates(job_dir, candidates)
    # Validação Prévia Obrigatória
    val_res = validate_media_assets(job_dir, check_http=True)
    if not val_res["valid"]:
        raise RuntimeError("Falha na validação prévia de ativos de mídia. Studio não pode ser liberado.")
    generate_remotion_root_file(job_dir, candidates)
    if candidates and load_canonical_plan(job_dir) is not None:
        from .trim_review import setup

        setup(job_dir, extend=True)
        from .runtime import digest, write_json
        write_json(job_dir/"preview-versions.json", {c["id"]:dict(version=c["version"],presentation=digest(c.get("presentation",{})))
                   for c in candidates if "id" in c and "version" in c})

    print("Preparação completa do Remotion Studio concluída com sucesso.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Orquestrador do Remotion Studio para o ClipForge")
    subparsers = parser.add_subparsers(dest="command")

    p_prepare = subparsers.add_parser("prepare-all", help="Gera proxies, legendas e composições para todos os candidatos 'passa'")
    p_prepare.add_argument("--job-dir", type=Path, required=True)
    p_prepare.add_argument("--source-video", type=Path, default=None, help="Caminho do vídeo original (opcional, detectado via source.json)")

    p_expand = subparsers.add_parser("ensure-proxy", help="Garante ou expande o proxy para um corte específico")
    p_expand.add_argument("--clip-id", required=True)
    p_expand.add_argument("--in-point", type=float, required=True)
    p_expand.add_argument("--out-point", type=float, required=True)
    p_expand.add_argument("--job-dir", type=Path, required=True)
    p_expand.add_argument("--source-video", type=Path, default=None, help="Caminho do vídeo original (opcional, detectado via source.json)")
    p_expand.add_argument("--headroom", type=float, default=DEFAULT_HEADROOM)

    p_validate = subparsers.add_parser("validate-assets", help="Executa pré-validação técnica obrigatória de todos os ativos de mídia")
    p_validate.add_argument("--job-dir", type=Path, required=True)
    p_validate.add_argument("--remotion-url", type=str, default="http://localhost:3000")
    p_validate.add_argument("--skip-http", action="store_true", help="Pular validação HTTP se o Studio não estiver rodando")

    p_status = subparsers.add_parser("status", help="Exibe status das composições e proxies")
    p_status.add_argument("--job-dir", type=Path, required=True)

    p_sync = subparsers.add_parser("sync-root", help="Regenera remotion/Root.tsx com todas as composições e ASD")
    p_sync.add_argument("--job-dir", type=Path, required=True)
    p_sync.add_argument("--skip-http", action="store_true", help="Valida os arquivos locais sem exigir o Studio HTTP durante a regeneração")

    for command in (p_prepare, p_expand, p_validate, p_status, p_sync):
        command.add_argument("--json", action="store_true", help="Resumo compacto; detalhes em studio.log.")
    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return
    if args.json:
        args.job_dir.mkdir(parents=True, exist_ok=True)
        log_path = args.job_dir / "studio.log"
        try:
            with log_path.open("a", encoding="utf-8") as log:
                with redirect_stdout(log), redirect_stderr(log):
                    execute_command(args)
            print(json.dumps({"status": "executed", "job": str(args.job_dir.resolve()), "log": str(log_path.resolve())}))
        except Exception as error:
            print(json.dumps({"status": "failed", "error": getattr(error, "message", str(error))[:1600], "log": str(log_path.resolve())}))
            raise SystemExit(1)
    else:
        execute_command(args)


def execute_command(args) -> None:
    from .runtime import operation_lock
    if args.command in {"prepare-all", "sync-root", "ensure-proxy"}:
        with operation_lock(Path("public/.clipforge-production.lock")):
            _execute_command(args)
    else:
        _execute_command(args)


def _execute_command(args) -> None:

    if args.command == "prepare-all":
        prepare_all(args.job_dir, args.source_video)
    elif args.command == "sync-root":
        if not validate_media_assets(args.job_dir, check_http=not args.skip_http)["valid"]:
            raise ValueError("Pré-validação de mídia falhou.")
        candidates = get_passed_candidates(args.job_dir)
        generate_remotion_root_file(args.job_dir, candidates)
        print("Root.tsx sincronizado com sucesso.")
    elif args.command == "validate-assets":
        if not validate_media_assets(args.job_dir, args.remotion_url, check_http=not args.skip_http)["valid"]:
            raise ValueError("Pré-validação de mídia falhou.")
    elif args.command == "ensure-proxy":
        candidates = get_passed_candidates(args.job_dir)
        target = next((c for c in candidates if c["id"] == args.clip_id), None)
        if not target:
            raise ValueError(f"Candidato {args.clip_id} não encontrado entre os aprovados.")
        if load_canonical_plan(args.job_dir) is not None:
            start, end, _ = resolve_candidate_limits(target)
            if (round(args.in_point, 3), round(args.out_point, 3)) != (start, end):
                raise ValueError("Persista e valide a nova versão no edit-plan.json antes de expandir o proxy.")
        resolved_video = resolve_source_video(args.job_dir, args.source_video)
        entry = ensure_proxy_for_candidate(
            args.job_dir,
            resolved_video,
            target,
            requested_in=args.in_point,
            requested_out=args.out_point,
            headroom=args.headroom
        )
        print("Proxy garantido:", entry)
        # Regenerar legendas e root se necessário
        export_subtitles_for_candidates(args.job_dir, candidates)
        if not validate_media_assets(args.job_dir)["valid"]:
            raise ValueError("Pré-validação de mídia falhou.")
        generate_remotion_root_file(args.job_dir, candidates)
    elif args.command == "status":
        candidates = get_passed_candidates(args.job_dir)
        manifest = load_proxy_manifest(args.job_dir)
        print(f"Candidatos passa: {len(candidates)}")
        print(f"Proxies catalogados no manifesto: {len(manifest)}")
        for m in manifest:
            print(f"  - {m['clip_id']}: {m['headroom_start']}s -> {m['headroom_end']}s ({m['headroom_duration']}s) [{m.get('file_size_bytes', 0)/(1024*1024):.1f} MB]")


if __name__ == "__main__":
    main()
