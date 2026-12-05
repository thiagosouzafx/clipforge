"""
clipforge.generate_all_tracking
===============================

Utilitário oficial e portável para cálculo em lote do auto-reframe cinematográfico 9:16,
com suporte a perfis de enquadramento configuráveis (culto_palco_central, generic_single_presenter,
multi_speaker, multicamera, wide_context) e validação pela Barreira de Qualidade Independente.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from dataclasses import asdict
from contextlib import redirect_stdout, redirect_stderr
from typing import Any, Dict, List, Optional

from clipforge.tracking import (
    BUILTIN_PROFILES,
    TrackingMode,
    TrackingProfile,
    calculate_clip_tracking,
    export_remotion_tracking_ts,
    get_tracking_profile,
)
from clipforge.runtime import digest, file_identity, file_sha256, operation_lock, read_json, write_json


def auto_detect_profile(job_dir: Path) -> str:
    """Detecta automaticamente o perfil adequado com base na configuração do job ou nome."""
    config_file = job_dir / "project-config.yaml"
    if config_file.exists():
        try:
            import yaml  # type: ignore
            with open(config_file, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f)
                p = cfg.get("tracking", {}).get("profile") or cfg.get("tracking", {}).get("mode")
                if p:
                    return str(p)
        except Exception:
            pass

    # Heurística de fallback: jobs específicos do piloto do culto usam palco central
    job_str = str(job_dir).lower()
    if "culto" in job_str:
        return "culto_palco_central"

    return "generic_single_presenter"


def run_batch_tracking(
    job_dir: Path,
    profile_name: Optional[str] = None,
    model_path: Path = Path("models/tracking/yolov5n.onnx"),
    sample_interval: float = 0.5,
    output_json: Optional[Path] = None,
    output_ts: Optional[Path] = None,
    resume: bool = False,
) -> Dict[str, Any]:
    """Calcula e valida as trajetórias de todos os cortes do job especificado."""
    if not job_dir.exists():
        raise FileNotFoundError(f"Diretório de job não encontrado: {job_dir}")

    resolved_profile_name = profile_name or auto_detect_profile(job_dir)
    profile = get_tracking_profile(resolved_profile_name)

    # Localiza a lista de cortes (edit-plan.json > approved-candidates-catalog.json > expanded-candidates-catalog.json)
    plan_path = job_dir / "edit-plan.json"
    approved_path = job_dir / "approved-candidates-catalog.json"
    catalog_path = job_dir / "expanded-candidates-catalog.json"

    clips: List[Dict[str, Any]] = []
    if plan_path.exists():
        with open(plan_path, "r", encoding="utf-8-sig") as f:
            plan = json.load(f)
            clips = plan.get("clips", [])
    elif approved_path.exists():
        with open(approved_path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
            clips = data.get("candidates", [])
    elif catalog_path.exists():
        with open(catalog_path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
            clips = [c for c in data.get("candidates", []) if c.get("adjudicated_verdict") == "passa"]

    if not clips:
        raise ValueError(f"Nenhum corte encontrado para processar tracking em {job_dir}")

    print(f"=== ClipForge Batch Tracking ===")
    print(f"Job: {job_dir}")
    print(f"Perfil: {profile.name} (Modo: {profile.mode.value})")
    print(f"Total de cortes: {len(clips)}")
    print(f"Intervalo de amostragem: {sample_interval}s\n")

    all_tracking: Dict[str, Any] = {}
    out_json_path = output_json or (job_dir / "tracking_manifest.json")
    cached = read_json(out_json_path) if resume and out_json_path.exists() else {}
    model_identity = {"file": file_identity(model_path), "sha256": file_sha256(model_path)}
    engine = file_sha256(Path(__file__).with_name("tracking.py"))
    cache_hits = 0
    passed_count = 0
    blocked_count = 0

    for idx, c in enumerate(clips, 1):
        cid = c["id"]
        # Master pré-cortado ou busca pelo source original
        master_path = Path(f"public/masters/{cid}-master.mp4")

        start_sec = 0.0
        end_sec = None
        source_vid = master_path

        if plan_path.exists() and plan.get("source", {}).get("path"):
            source_vid = (job_dir / plan["source"]["path"]).resolve()
            start_sec = float(c["source_start_seconds"])
            end_sec = float(c["source_end_seconds"])

        elif not master_path.exists():
            # Tenta usar o vídeo fonte do job
            source_json = job_dir / "source.json"
            if source_json.exists():
                with open(source_json, "r", encoding="utf-8-sig") as f:
                    sdata = json.load(f)
                    p_str = sdata.get("source_identity", {}).get("path")
                    if p_str and Path(p_str).exists():
                        source_vid = Path(p_str)
                        start_sec = float(c.get("in_point_seconds") or c.get("source_start_seconds") or c.get("recommended_window", {}).get("start_time", 0.0))
                        end_sec = float(c.get("out_point_seconds") or c.get("source_end_seconds") or c.get("recommended_window", {}).get("end_time", 0.0))

        if not source_vid.exists():
            print(f"[{idx}/{len(clips)}] AVISO: Mídia fonte não encontrada para '{cid}'. Ignorando.")
            raise FileNotFoundError(f"Fonte de {cid} ausente.")

        print(f"[{idx}/{len(clips)}] Rastreando {cid}...")
        cache_key = digest({"source": file_identity(source_vid), "start": start_sec, "end": end_sec,
                            "sample": sample_interval, "profile": asdict(profile), "model": model_identity,
                            "engine": engine})
        previous = cached.get(cid, {})
        raw_previous = {k: v for k, v in previous.items() if not k.startswith("_cache")}
        if previous.get("_cache_key") == cache_key and previous.get("_cache_result") == digest(raw_previous):
            t_data = dict(previous)
            cache_hits += 1
        else:
            t_data = calculate_clip_tracking(
                source_video_path=source_vid, start_seconds=start_sec, end_seconds=end_sec,
                sample_interval=sample_interval, model_path=model_path, profile=profile,
            )
        t_data["version"] = c.get("version", 1)
        t_data["_cache_key"] = cache_key
        t_data["_cache_result"] = digest({k: v for k, v in t_data.items() if not k.startswith("_cache")})
        all_tracking[cid] = t_data
        write_json(out_json_path, {**cached, **all_tracking})

        is_valid = t_data.get("is_valid_for_review", False)
        if is_valid:
            passed_count += 1
            status_str = "APROVADO"
        else:
            blocked_count += 1
            status_str = "BLOQUEADO"

        print(
            f"  -> [{status_str}] Detecção: {t_data['detection_rate']*100:.1f}%, "
            f"No Crop: {t_data['subject_contained_rate']*100:.1f}%, "
            f"Pan: [{t_data['min_camera_x']:.1f}..{t_data['max_camera_x']:.1f}] ({t_data['pan_range_px']:.1f} px)"
        )
        if t_data.get("validation_issues"):
            for issue in t_data["validation_issues"]:
                print(f"     * Falha: {issue}")

    # Salva manifesto JSON
    out_json_path = output_json or (job_dir / "tracking_manifest.json")
    write_json(out_json_path, all_tracking)
    print(f"\nManifesto de tracking salvo em: {out_json_path}")

    # Exporta para TypeScript Remotion
    out_ts_path = output_ts or Path("remotion/tracking/index.ts")
    export_remotion_tracking_ts(out_ts_path, all_tracking)
    print(f"Keyframes Remotion exportados em: {out_ts_path}")

    print(f"\nResumo: {passed_count} aprovados, {blocked_count} bloqueados de {len(all_tracking)} processados.")
    return {
        "all_tracking": all_tracking,
        "passed_count": passed_count,
        "blocked_count": blocked_count,
        "profile": profile.name,
        "cache_hits": cache_hits,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="ClipForge Portável — Geração e Validação de Tracking em Lote")
    parser.add_argument(
        "--job-dir",
        type=Path,
        required=True,
        help="Diretório do job",
    )
    parser.add_argument(
        "--profile",
        type=str,
        default=None,
        choices=list(BUILTIN_PROFILES.keys()) + [m.value for m in TrackingMode],
        help="Perfil ou modo de tracking (padrão: auto-detect)",
    )
    parser.add_argument(
        "--model",
        type=Path,
        default=Path("models/tracking/yolov5n.onnx"),
        help="Caminho do modelo ONNX YOLOv5n",
    )
    parser.add_argument(
        "--sample-interval",
        type=float,
        default=0.5,
        help="Intervalo de amostragem em segundos (padrão: 0.5s = 2 Hz)",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="Caminho de saída para tracking_manifest.json",
    )
    parser.add_argument(
        "--output-ts",
        type=Path,
        default=None,
        help="Caminho de saída para remotion/tracking/index.ts",
    )
    parser.add_argument(
        "--require-all-passed",
        action="store_true",
        help="Retorna código de erro 1 se algum corte for bloqueado",
    )

    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--json", action="store_true", help="Resumo compacto; detalhes no log do job.")
    args = parser.parse_args()

    try:
        args.job_dir.mkdir(parents=True, exist_ok=True)
        with operation_lock(Path("public/.clipforge-production.lock")):
            with (args.job_dir / "tracking.log").open("a", encoding="utf-8") as log:
                with redirect_stdout(log), redirect_stderr(log):
                    summary = run_batch_tracking(
                        job_dir=args.job_dir, profile_name=args.profile, model_path=args.model,
                        sample_interval=args.sample_interval, output_json=args.output_json,
                        output_ts=args.output_ts, resume=args.resume,
                    )
        print(json.dumps({k: v for k, v in summary.items() if k != "all_tracking"}, ensure_ascii=False))
        if args.require_all_passed and summary["blocked_count"] > 0:
            print(f"Erro: {summary['blocked_count']} corte(s) foram bloqueados pela Barreira de Qualidade.")
            return 1
        return 0
    except Exception as exc:
        print(f"Erro na execução do batch tracking: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
