"""Gatekeeper Semântico do ClipForge.

Validador de autorização de produção e barreira contra renderização indevida.
Garante a integridade do pipeline editorial antes de qualquer despacho de renderização.

MODELO DE SEGURANÇA E DEFESA EM PROFUNDIDADE:
Este módulo opera na Camada 2 (Software) da arquitetura de segurança do ClipForge.
Ele valida formalmente o caminho oficial de produção antes do acionamento de renderizadores.
IMPORTANTE: Este validador NÃO restringe permissões no nível de sistema operacional (Camada 3).
Um agente ou processo com permissões irrestritas no terminal do SO possui a capacidade física
de executar FFmpeg ou outros binários diretamente, a menos que o ambiente de execução
esteja isolado por mecanismos de sandbox, containers ou políticas de controle de acesso do SO.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable

from jsonschema import Draft202012Validator, ValidationError

# Schema padrão do plano editorial no pacote de skill
DEFAULT_SCHEMA_PATH = (
    Path(__file__).resolve().parent.parent
    / "clipforge"
    / "schemas"
    / "edit-plan.schema.json"
)

# Campos operacionais que podem mudar após a aprovação humana sem alterar
# o conteúdo visual, editorial ou a parametrização do corte.
OPERATIONAL_CLIP_FIELDS: frozenset[str] = frozenset(
    {
        "render_status",
        "render_path",
        "preview_path",
        "social_copy",
        "approval_snapshot_sha256",
    }
)

# Tolerância padrão de arredondamento de timecodes (1 frame a ~24 FPS = 0.0417s)
DEFAULT_FRAME_TOLERANCE_SECONDS: float = 0.042


class GatekeeperError(Exception):
    """Exceção base para erros do Gatekeeper."""


class SchemaValidationError(GatekeeperError):
    """Erro de conformidade com o JSON Schema."""


class SemanticCheckError(GatekeeperError):
    """Erro em verificação semântica de regras de negócio."""


class MediaProbeError(GatekeeperError):
    """Erro na inspeção técnica da mídia de origem."""


@dataclass
class MediaMetadata:
    """Metadados técnicos inspecionados da mídia de origem."""

    duration_seconds: float
    width: int | None = None
    height: int | None = None
    fps: float | None = None


@dataclass
class GatekeeperResult:
    """Resultado estruturado da validação de um corte pelo Gatekeeper."""

    authorized: bool
    clip_id: str
    reasons: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)
    snapshot_sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "authorized": self.authorized,
            "clip_id": self.clip_id,
            "reasons": self.reasons,
            "evidence": self.evidence,
            "snapshot_sha256": self.snapshot_sha256,
        }


def canonical_json_encode(data: Any) -> bytes:
    """Serializa uma estrutura de dados Python em JSON canônico RFC 8785 aproximado.

    Garante determinismo de bytes ordenando chaves lexicograficamente e eliminando
    espaços supérfluos entre separadores, codificado em UTF-8.
    """
    return json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def build_snapshot_payload(plan: dict[str, Any], clip: dict[str, Any]) -> dict[str, Any]:
    """Constrói o dicionário de dados canônicos que definem a aprovação de um corte.

    Vincula deterministicamente:
    1. Identidade e configuração do projeto (`project_id`, `duration_policy`);
    2. Identidade da fonte (`source`, incluindo path, duração e hash);
    3. Conteúdo material do corte (`clip`), excluindo apenas campos puramente operacionais
       de execução (render_status, render_path, preview_path, approval_snapshot_sha256).
    """
    material_clip = {
        k: v for k, v in clip.items() if k not in OPERATIONAL_CLIP_FIELDS
    }
    return {
        "project_id": plan.get("project_id"),
        "source": plan.get("source"),
        "duration_policy": plan.get("duration_policy"),
        "clip": material_clip,
    }


def calculate_approval_snapshot(plan: dict[str, Any], clip: dict[str, Any]) -> str:
    """Calcula o hash SHA-256 do snapshot canônico de aprovação para um corte.

    NOTA DE SEGURANÇA EDITORIAL:
    Esta função é puramente determinística e computa a impressão digital criptográfica
    dos parâmetros aprováveis do corte. Ela NÃO altera o campo `human_decision`, NÃO
    marca o corte como aprovado e NÃO substitui a autorização humana explícita.
    A aprovação válida deve decorrer unicamente de um ato explícito e registrado do usuário
    no fluxo de curadoria do agente.
    """
    payload = build_snapshot_payload(plan, clip)
    canonical_bytes = canonical_json_encode(payload)
    return hashlib.sha256(canonical_bytes).hexdigest()


def editorial_digest(plan: dict, clip: dict) -> str:
    fields = ("id", "source_start_seconds", "source_end_seconds", "central_idea",
              "development", "ending", "context_dependencies", "evidence")
    payload = {"source": plan.get("source"), "content": {k: clip.get(k) for k in fields}}
    return hashlib.sha256(canonical_json_encode(payload)).hexdigest()


def review_errors(plan: dict, clip: dict) -> list[str]:
    errors = []
    human = clip.get("human_editorial_approval")
    if human is not None:
        if human.get("version") != clip.get("editorial_version", clip.get("version")):
            errors.append("Decisão editorial humana pertence a outra versão.")
        if human.get("editorial_sha256") != editorial_digest(plan, clip):
            errors.append("Conteúdo diverge da decisão editorial humana.")
        if not isinstance(human.get("notes"), str) or not human["notes"].strip():
            errors.append("Decisão editorial humana sem registro.")
        return errors
    version = clip.get("editorial_version", clip["version"])
    if not 1 <= version <= clip["version"]:
        errors.append("editorial_version inválida.")
    if version != clip["version"] and clip.get("editorial_sha256") != editorial_digest(plan, clip):
        errors.append("Reaproveitamento editorial sem hash de conteúdo válido.")
    reviews = clip.get("reviews", [])
    by_role = {role: [r for r in reviews if r.get("role") == role] for role in "ABC"}
    if any(len(items) != 1 for items in by_role.values()):
        return errors + ["O plano atual deve conter exatamente um parecer efetivo por papel A/B/C; preserve rodadas antigas no histórico."]
    ordered = [by_role[role][0] for role in "ABC"]
    if len({r.get("reviewer_id") for r in ordered}) != 3:
        errors.append("A/B/C exigem três IDs de revisores distintos.")
    for index, review in enumerate(ordered):
        label = review["role"]
        reviewed = review.get("candidate_version")
        if review.get("candidate_id") != clip["id"]:
            errors.append(f"{label}: parecer pertence a outro candidato ou não identifica o candidato.")
        if not isinstance(reviewed, int) or not 1 <= reviewed <= version:
            errors.append(f"{label}: versão editorial divergente.")
        elif reviewed != version:
            successor = ordered[index + 1] if index < 2 else None
            expected = {"role": successor["role"], "candidate_version": successor.get("candidate_version")} if successor else None
            if (expected is None or review.get("continued_by") != expected
                    or not isinstance(expected["candidate_version"], int)
                    or expected["candidate_version"] < reviewed):
                errors.append(f"{label}: parecer anterior sem encadeamento explícito até a versão editorial vigente.")
        if review.get("status") != "passa" or not review.get("blind_first_round") or review.get("critical_blockers"):
            errors.append(f"{label}: decisão, independência ou bloqueios incompatíveis com aceite.")
        if not any(isinstance(note, str) and note.strip() for note in review.get("notes", [])):
            errors.append(f"{label}: falta justificativa compacta.")
        if any(c.get("status") in {"revisar", "rejeitar", "blocked"} for c in review.get("criteria", [])):
            errors.append(f"{label}: critérios com pendências no parecer efetivo.")
    return errors


def probe_media_file(path: Path | str, timeout_seconds: float = 10.0) -> MediaMetadata:
    """Inspeciona a mídia de origem via ffprobe para obter duração e parâmetros reais."""
    media_path = Path(path).resolve()
    if not media_path.is_file():
        raise MediaProbeError(f"Arquivo de mídia não encontrado no disco: {media_path}")

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=width,height,r_frame_rate",
        "-of",
        "json",
        str(media_path),
    ]
    try:
        res = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except FileNotFoundError as err:
        raise MediaProbeError(f"ffprobe não encontrado no sistema operacional: {err}") from err
    except subprocess.TimeoutExpired as err:
        raise MediaProbeError(
            f"ffprobe excedeu o tempo limite ({timeout_seconds}s) ao inspecionar {media_path}"
        ) from err
    except Exception as err:
        raise MediaProbeError(f"Erro ao invocar ffprobe em {media_path}: {err}") from err

    if res.returncode != 0:
        raise MediaProbeError(
            f"ffprobe falhou com código de saída {res.returncode}: {res.stderr.strip()}"
        )

    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError as err:
        raise MediaProbeError(f"Saída do ffprobe não é JSON legível: {err}") from err

    duration_str = data.get("format", {}).get("duration")
    if not duration_str:
        raise MediaProbeError(f"ffprobe não encontrou duração no container: {media_path}")

    try:
        duration = float(duration_str)
        if duration <= 0:
            raise ValueError("Duração retornada deve ser estritamente positiva.")
    except ValueError as err:
        raise MediaProbeError(f"Duração inválida do ffprobe ('{duration_str}'): {err}") from err

    width = None
    height = None
    fps = None
    streams = data.get("streams", [])
    for st in streams:
        if st.get("width") and st.get("height") and width is None:
            try:
                width = int(st["width"])
                height = int(st["height"])
            except (ValueError, TypeError):
                pass
        r_frame_rate = st.get("r_frame_rate")
        if r_frame_rate and fps is None and "/" in r_frame_rate:
            num, den = r_frame_rate.split("/", 1)
            try:
                den_f = float(den)
                if den_f > 0:
                    fps = float(num) / den_f
            except (ValueError, ZeroDivisionError):
                pass

    return MediaMetadata(
        duration_seconds=duration,
        width=width,
        height=height,
        fps=fps,
    )


class Gatekeeper:
    """Validador central de autorização de produção para cortes editoriais."""

    def __init__(
        self,
        schema_path: Path | str | None = None,
        media_prober: Callable[[Path | str], MediaMetadata] | None = None,
        default_frame_tolerance: float = DEFAULT_FRAME_TOLERANCE_SECONDS,
    ):
        self.schema_path = Path(schema_path or DEFAULT_SCHEMA_PATH).resolve()
        if not self.schema_path.is_file():
            raise GatekeeperError(f"Arquivo de schema JSON não encontrado: {self.schema_path}")

        with open(self.schema_path, "r", encoding="utf-8-sig") as f:
            self.schema_data = json.load(f)

        Draft202012Validator.check_schema(self.schema_data)
        self.validator = Draft202012Validator(self.schema_data)
        self.media_prober = media_prober or probe_media_file
        self.default_frame_tolerance = default_frame_tolerance

    def load_plan(self, plan_or_path: dict[str, Any] | Path | str) -> tuple[dict[str, Any], Path]:
        """Carrega e decodifica o plano editorial a partir de dict ou arquivo."""
        if isinstance(plan_or_path, dict):
            return plan_or_path, Path.cwd()

        plan_path = Path(plan_or_path).resolve()
        if not plan_path.is_file():
            raise GatekeeperError(f"Arquivo do plano editorial não encontrado: {plan_path}")

        try:
            with open(plan_path, "r", encoding="utf-8-sig") as f:
                plan_data = json.load(f)
        except json.JSONDecodeError as err:
            raise GatekeeperError(f"Arquivo do plano editorial contém JSON inválido ({plan_path}): {err}") from err

        return plan_data, plan_path.parent

    def verify_clip(
        self,
        plan_or_path: dict[str, Any] | Path | str,
        clip_id: str,
        base_dir: Path | str | None = None,
    ) -> GatekeeperResult:
        """Executa a validação completa de autorização para produção de um corte específico.

        Aplica a abordagem 'fail-closed': qualquer falha, inconsistência, dado ausente
        ou impossibilidade de comprovar a integridade dos parâmetros bloqueia a autorização.
        """
        reasons: list[str] = []
        evidence: dict[str, Any] = {}

        try:
            plan, plan_base_dir = self.load_plan(plan_or_path)
        except GatekeeperError as err:
            return GatekeeperResult(
                authorized=False,
                clip_id=clip_id,
                reasons=[str(err)],
                evidence={"plan_loaded": False},
            )

        if base_dir is not None:
            plan_base_dir = Path(base_dir).resolve()

        # 1. Validação estrutural de Schema (Draft 2020-12)
        schema_errors = list(self.validator.iter_errors(plan))
        if schema_errors:
            error_details = [
                f"{err.json_path or 'raiz'}: {err.message}"
                for err in schema_errors[:10]
            ]
            return GatekeeperResult(
                authorized=False,
                clip_id=clip_id,
                reasons=[f"Plano editorial viola o schema JSON: {', '.join(error_details)}"],
                evidence={"schema_valid": False, "total_schema_errors": len(schema_errors)},
            )
        evidence["schema_valid"] = True

        # 2. Localização do corte no plano
        clips = plan.get("clips", [])
        matched_clips = [c for c in clips if isinstance(c, dict) and c.get("id") == clip_id]
        if not matched_clips:
            return GatekeeperResult(
                authorized=False,
                clip_id=clip_id,
                reasons=[f"Corte com id '{clip_id}' não encontrado na lista de cortes do plano editorial."],
                evidence=evidence,
            )
        if len(matched_clips) > 1:
            return GatekeeperResult(
                authorized=False,
                clip_id=clip_id,
                reasons=[
                    f"Identificador de corte ambíguo: foram encontrados {len(matched_clips)} cortes "
                    f"com o mesmo id '{clip_id}' no plano editorial."
                ],
                evidence={"duplicate_clip_ids": len(matched_clips)},
            )
        clip = matched_clips[0]
        evidence["clip_found"] = True

        # 3. Barreira de Curadoria Editorial
        curation_status = clip.get("curation_status")
        if curation_status != "passed":
            reasons.append(
                f"Status de curadoria não aprovado: '{curation_status}'. "
                f"A produção exige 'passed' com revisões A, B e C favoráveis."
            )
        else:
            evidence["curation_status"] = "passed"
            reasons.extend(review_errors(plan, clip))

        # 4. Barreira de Aprovação Humana
        human_decision = clip.get("human_decision")
        if human_decision != "approved":
            reasons.append(
                f"Decisão humana não autorizada: '{human_decision}'. "
                f"A produção exige autorização humana explícita ('approved')."
            )
        else:
            evidence["human_decision"] = "approved"

        # 5. Correspondência de Versão de Aprovação (Anti-Stale Approval)
        clip_version = clip.get("version")
        human_approval_version = clip.get("human_approval_version")
        if human_approval_version != clip_version:
            reasons.append(
                f"Aprovação humana obsoleta ou inconsistente: o corte está na versão {clip_version}, "
                f"mas human_approval_version é {human_approval_version}."
            )
        else:
            evidence["version_match"] = True
            evidence["approved_version"] = clip_version

        # 6. Aritmética Temporal e Limites
        start_s = clip.get("source_start_seconds")
        end_s = clip.get("source_end_seconds")
        duration_s = clip.get("duration_seconds")

        if start_s is None or start_s < 0:
            reasons.append(f"source_start_seconds inválido: {start_s} (deve ser número >= 0).")
        if end_s is None or end_s <= 0:
            reasons.append(f"source_end_seconds inválido: {end_s} (deve ser número > 0).")
        if start_s is not None and end_s is not None and start_s >= end_s:
            reasons.append(f"Timecodes temporais invertidos: start ({start_s}s) >= end ({end_s}s).")

        # 7. Coerência entre limites e duração declarada
        source_fps = plan.get("source", {}).get("fps")
        frame_tolerance = (
            (1.0 / source_fps)
            if (source_fps and isinstance(source_fps, (int, float)) and source_fps > 0)
            else self.default_frame_tolerance
        )

        if start_s is not None and end_s is not None and start_s < end_s:
            pres_intervals = (clip.get("presentation") or {}).get("sourceIntervals")
            if isinstance(pres_intervals, list) and len(pres_intervals) > 0:
                iv_min = min(float(iv["sourceStart"]) for iv in pres_intervals)
                iv_max = max(float(iv["sourceEnd"]) for iv in pres_intervals)
                if abs(iv_min - start_s) > frame_tolerance or abs(iv_max - end_s) > frame_tolerance:
                    reasons.append(
                        f"sourceIntervals ({iv_min:.3f}s–{iv_max:.3f}s) diverge dos limites do corte ({start_s:.3f}s–{end_s:.3f}s)."
                    )
                calculated_duration = sum(
                    max(0.0, float(iv["sourceEnd"]) - float(iv["sourceStart"]))
                    for iv in pres_intervals
                )
            else:
                calculated_duration = end_s - start_s
            if duration_s is None or abs(duration_s - calculated_duration) > frame_tolerance:
                reasons.append(
                    f"Duração declarada ({duration_s}s) incoerente com a diferença temporal dos limites "
                    f"({end_s}s - {start_s}s = {calculated_duration:.4f}s; "
                    f"tolerância permitida: ±{frame_tolerance:.4f}s)."
                )
            else:
                evidence["timecodes_valid"] = {
                    "start_seconds": start_s,
                    "end_seconds": end_s,
                    "calculated_duration": calculated_duration,
                    "declared_duration": duration_s,
                    "frame_tolerance_applied": frame_tolerance,
                }

        # 7b. Verificação de conformidade com a política de duração bounded
        duration_policy = plan.get("duration_policy", {})
        if duration_policy.get("mode") == "bounded" and duration_s is not None:
            min_sec = duration_policy.get("min_seconds")
            max_sec = duration_policy.get("max_seconds")
            if min_sec is not None and duration_s < (min_sec - frame_tolerance):
                reasons.append(
                    f"Duração do corte ({duration_s:.3f}s) inferior ao limite mínimo da política bounded ({min_sec:.3f}s)."
                )
            if max_sec is not None and duration_s > (max_sec + frame_tolerance):
                reasons.append(
                    f"Duração do corte ({duration_s:.3f}s) superior ao limite máximo da política bounded ({max_sec:.3f}s)."
                )

        # 8. Verificação de Arquivo de Mídia e Duração Real da Fonte
        source_info = plan.get("source", {})
        raw_source_path = source_info.get("path")
        declared_source_duration = source_info.get("duration_seconds")

        if not raw_source_path:
            reasons.append("Propriedade source.path ausente ou vazia no plano editorial.")
        else:
            resolved_source_path = Path(raw_source_path)
            if not resolved_source_path.is_absolute():
                resolved_source_path = (plan_base_dir / resolved_source_path).resolve()

            try:
                media_meta = self.media_prober(resolved_source_path)
                real_duration = media_meta.duration_seconds
                evidence["source_probe"] = {
                    "path": str(resolved_source_path),
                    "real_duration_seconds": real_duration,
                    "fps": media_meta.fps,
                    "width": media_meta.width,
                    "height": media_meta.height,
                }

                # Limite final não pode exceder duração física da mídia
                probe_fps = media_meta.fps or source_fps or 24.0
                end_tolerance = 1.0 / probe_fps if probe_fps > 0 else frame_tolerance
                if end_s is not None and end_s > (real_duration + end_tolerance):
                    reasons.append(
                        f"source_end_seconds ({end_s}s) excede a duração física real da mídia de origem "
                        f"({real_duration:.3f}s; arquivo: {resolved_source_path.name})."
                    )

                # Duração declarada no plano deve ser coerente com a duração da mídia
                if (
                    declared_source_duration is not None
                    and abs(declared_source_duration - real_duration) > max(end_tolerance, 0.2)
                ):
                    reasons.append(
                        f"source.duration_seconds declarado ({declared_source_duration}s) diverge da "
                        f"duração física da mídia ({real_duration:.3f}s)."
                    )

            except MediaProbeError as err:
                reasons.append(f"Impossível verificar a mídia de origem: {err}")
            except Exception as err:
                reasons.append(f"Erro inesperado durante verificação de mídia: {err}")

        # 9. Verificação Criptográfica do Snapshot SHA-256 (Anti-Bait-and-Switch)
        expected_hash = calculate_approval_snapshot(plan, clip)
        actual_hash = clip.get("approval_snapshot_sha256")

        if not actual_hash:
            reasons.append(
                "approval_snapshot_sha256 ausente no registro do corte. "
                "Cortes para produção devem possuir o hash canônico da aprovação humana."
            )
        elif actual_hash.lower() != expected_hash.lower():
            reasons.append(
                f"Snapshot de aprovação SHA-256 divergente (detecção de alteração de conteúdo pós-aprovação): "
                f"registrado='{actual_hash}', esperado='{expected_hash}'."
            )
        else:
            evidence["snapshot_verified"] = True
            evidence["expected_snapshot_sha256"] = expected_hash

        authorized = len(reasons) == 0
        return GatekeeperResult(
            authorized=authorized,
            clip_id=clip_id,
            reasons=reasons,
            evidence=evidence,
            snapshot_sha256=expected_hash,
        )


def main(
    argv: list[str] | None = None,
    gatekeeper: Gatekeeper | None = None,
) -> int:
    """Ponto de entrada de linha de comando para o Gatekeeper do ClipForge."""
    parser = argparse.ArgumentParser(
        prog="render_gate",
        description=(
            "ClipForge Semantic Gatekeeper: Validador de autorização pré-render.\n"
            "Verifica schema, curadoria, aprovação humana explícita, limites temporais,\n"
            "integridade do arquivo de mídia e snapshot criptográfico SHA-256.\n\n"
            "NOTA: Opera na Camada 2 (Software). Não restringe comandos shell diretos do SO."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--plan",
        "-p",
        required=True,
        help="Caminho do arquivo JSON do plano editorial (edit-plan.json).",
    )
    parser.add_argument(
        "--clip-id",
        "-c",
        required=True,
        help="Identificador único do corte a validar (ex: clip-001).",
    )
    parser.add_argument(
        "--schema",
        "-s",
        default=None,
        help="Caminho customizado do schema edit-plan.schema.json (opcional).",
    )
    parser.add_argument(
        "--base-dir",
        "-b",
        default=None,
        help="Diretório-base para resolução de caminhos relativos de mídia (opcional).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Retorna o resultado em formato JSON estruturado na saída padrão.",
    )
    parser.add_argument(
        "--compute-snapshot",
        action="store_true",
        help=(
            "Utilitário: calcula e imprime o hash SHA-256 do snapshot para o corte indicado, "
            "sem autorizá-lo para produção."
        ),
    )

    args = parser.parse_args(argv)

    if gatekeeper is None:
        try:
            gatekeeper = Gatekeeper(schema_path=args.schema)
        except Exception as err:
            sys.stderr.write(f"[ERRO OPERACIONAL] Falha ao inicializar o Gatekeeper: {err}\n")
            return 2

    plan_path = Path(args.plan)
    if not plan_path.is_file():
        sys.stderr.write(f"[ERRO OPERACIONAL] Arquivo do plano editorial não encontrado: {args.plan}\n")
        return 2

    # Modo utilitário: apenas calcular o hash do snapshot
    if args.compute_snapshot:
        try:
            plan, _ = gatekeeper.load_plan(args.plan)
            clips = [c for c in plan.get("clips", []) if isinstance(c, dict) and c.get("id") == args.clip_id]
            if not clips:
                sys.stderr.write(f"[ERRO] Corte '{args.clip_id}' não encontrado no plano.\n")
                return 2
            if len(clips) > 1:
                sys.stderr.write(f"[ERRO] Corte ambíguo: encontrados {len(clips)} cortes com id '{args.clip_id}'.\n")
                return 2
            snapshot_hash = calculate_approval_snapshot(plan, clips[0])
            if args.json:
                print(json.dumps({"clip_id": args.clip_id, "snapshot_sha256": snapshot_hash}, indent=2))
            else:
                print(snapshot_hash)
            return 0
        except Exception as err:
            sys.stderr.write(f"[ERRO OPERACIONAL] Falha no cálculo do snapshot: {err}\n")
            return 2

    # Modo padrão: validação completa do corte
    result = gatekeeper.verify_clip(
        plan_or_path=args.plan,
        clip_id=args.clip_id,
        base_dir=args.base_dir,
    )

    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        if result.authorized:
            print(f"[AUTORIZADO] Corte '{result.clip_id}' cumpriu todos os critérios semânticos e de integridade.")
            print(f"Snapshot SHA-256: {result.snapshot_sha256}")
            print("Evidências validadas:")
            for k, v in result.evidence.items():
                print(f"  - {k}: {v}")
        else:
            print(f"[BLOQUEADO] Corte '{result.clip_id}' NÃO está autorizado para produção.")
            print("Motivos impeditivos:")
            for reason in result.reasons:
                print(f"  * {reason}")

    return 0 if result.authorized else 1


if __name__ == "__main__":
    sys.exit(main())
