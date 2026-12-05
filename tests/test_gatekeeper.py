"""Suíte de testes automatizados do Gatekeeper Semântico do ClipForge.

Cobre integralmente os requisitos de autorização de produção:
1. Corte válido e aprovado é autorizado.
2. Curadoria pendente ou rejeitada bloqueia.
3. Aprovação humana ausente ou não aprovada bloqueia.
4. Versão de aprovação diferente da versão atual bloqueia (stale approval).
5. Hash ausente, inválido ou desatualizado bloqueia.
6. Alteração dos timecodes após a aprovação bloqueia (anti-bait-and-switch).
7. Alteração de qualquer campo material do corte bloqueia.
8. Mudança de estado operacional que não altera o conteúdo não invalida o snapshot.
9. Timecodes negativos, invertidos, fora da duração da fonte ou duração inconsistente bloqueiam.
10. Fonte inexistente ou metadados impossíveis de verificar bloqueiam (fail-closed).
11. Um plano inválido pelo schema nunca passa pelo Gatekeeper.
12. A interface de linha de comando (CLI) retorna códigos de saída e payloads corretos.
"""

import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from clipforge.gatekeeper import (
    Gatekeeper,
    GatekeeperResult,
    MediaMetadata,
    MediaProbeError,
    build_snapshot_payload,
    calculate_approval_snapshot,
    canonical_json_encode,
    probe_media_file,
    main as cli_main,
)


def make_test_plan(
    clip_id: str = "clip-001",
    version: int = 1,
    human_approval_version: int | None = 1,
    human_decision: str = "approved",
    curation_status: str = "passed",
    render_status: str = "queued",
    start_seconds: float = 10.0,
    end_seconds: float = 40.0,
    duration_seconds: float = 30.0,
    source_duration: float = 300.0,
    source_path: str = "source.mp4",
    approval_snapshot_sha256: str | None = None,
    render_path: str | None = None,
    preview_path: str | None = None,
) -> dict:
    """Cria uma estrutura de plano editorial completa e válida para testes."""
    reviews = []
    if curation_status == "passed":
        reviews = [
            {
                "candidate_id": clip_id,
                "candidate_version": version,
                "reviewer_id": "rev-a",
                "role": "A",
                "status": "passa",
                "blind_first_round": True,
                "criteria": [],
                "critical_blockers": [],
                "unverified_claims": [],
                "notes": ["Rubrica OK"],
            },
            {
                "candidate_id": clip_id,
                "candidate_version": version,
                "reviewer_id": "rev-b",
                "role": "B",
                "status": "passa",
                "blind_first_round": True,
                "criteria": [],
                "critical_blockers": [],
                "unverified_claims": [],
                "notes": ["Auditor cego OK"],
            },
            {
                "candidate_id": clip_id,
                "candidate_version": version,
                "reviewer_id": "rev-c",
                "role": "C",
                "status": "passa",
                "blind_first_round": True,
                "criteria": [],
                "critical_blockers": [],
                "unverified_claims": [],
                "notes": ["Contexto OK"],
            },
        ]
    elif curation_status in ("rejected", "blocked"):
        reviews = [
            {
                "candidate_id": clip_id,
                "candidate_version": version,
                "reviewer_id": "rev-b",
                "role": "B",
                "status": "rejeitar" if curation_status == "rejected" else "blocked",
                "blind_first_round": True,
                "criteria": [],
                "critical_blockers": ["inversao_sentido"],
                "unverified_claims": [],
                "notes": ["Rejeitado"],
            }
        ]

    clip = {
        "id": clip_id,
        "version": version,
        "title": "Corte de Teste Gatekeeper",
        "source_start_seconds": start_seconds,
        "source_end_seconds": end_seconds,
        "duration_seconds": duration_seconds,
        "hook": "Gancho inicial de teste",
        "central_idea": "Ideia central comprovada",
        "development": "Desenvolvimento do argumento",
        "ending": "Conclusão editorialmente satisfatória",
        "editorial_reason": "Justificativa editorial baseada em transcrição",
        "speakers": ["Speaker 1"],
        "context_dependencies": [],
        "evidence": [
            {
                "start_seconds": start_seconds,
                "end_seconds": end_seconds,
                "quote": "Citação com timestamp exato.",
                "source_type": "transcript",
            }
        ],
        "reviews": reviews,
        "curation_status": curation_status,
        "human_decision": human_decision,
        "human_approval_version": human_approval_version,
        "render_status": render_status,
        "preview_path": preview_path,
        "render_path": render_path or ("renders/out.mp4" if render_status == "passed" else None),
        "approval_snapshot_sha256": approval_snapshot_sha256,
    }

    plan = {
        "schema_version": "2.0",
        "project_id": "proj-gatekeeper-test",
        "source": {
            "path": source_path,
            "duration_seconds": source_duration,
            "fps": 30.0,
            "width": 1920,
            "height": 1080,
            "sha256": "e" * 64,
        },
        "duration_policy": {
            "mode": "natural",
            "min_seconds": None,
            "max_seconds": None,
            "preferred_seconds": None,
        },
        "clips": [clip],
        "notes": ["Notas de teste"],
    }

    # Se o hash de snapshot não foi fixado, computa o hash canônico válido
    if approval_snapshot_sha256 is None and human_decision == "approved":
        valid_hash = calculate_approval_snapshot(plan, clip)
        clip["approval_snapshot_sha256"] = valid_hash

    return plan


class TestGatekeeper(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_dir = Path(self.temp_dir.name)
        # Criar um arquivo dummy de mídia para permitir teste de existência
        self.source_file = self.base_dir / "source.mp4"
        self.source_file.write_bytes(b"dummy_media_bytes")

        # Prober mock para testes sem necessidade de chamar binário externo
        self.mock_duration = 300.0
        self.mock_fps = 30.0

        def prober(path: Path | str) -> MediaMetadata:
            p = Path(path)
            if not p.is_file():
                raise MediaProbeError(f"Arquivo não encontrado: {p}")
            return MediaMetadata(
                duration_seconds=self.mock_duration,
                fps=self.mock_fps,
                width=1920,
                height=1080,
            )

        self.mock_prober = prober
        self.gatekeeper = Gatekeeper(media_prober=self.mock_prober)

    def tearDown(self):
        self.temp_dir.cleanup()

    # 1. Corte válido e aprovado é autorizado.
    def test_01_valid_approved_clip_is_authorized(self):
        plan = make_test_plan(
            source_path=self.source_file.name,
            source_duration=self.mock_duration,
        )
        res = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
        self.assertTrue(res.authorized, f"Deveria autorizar. Motivos: {res.reasons}")
        self.assertEqual(len(res.reasons), 0)
        self.assertTrue(res.evidence["schema_valid"])
        self.assertTrue(res.evidence["snapshot_verified"])
        self.assertEqual(res.evidence["approved_version"], 1)

    # 2. Curadoria pendente ou rejeitada bloqueia.
    def test_02_curation_not_passed_blocks(self):
        for status in ("in_review", "discovered", "revise", "rejected", "blocked"):
            with self.subTest(curation_status=status):
                plan = make_test_plan(
                    curation_status=status,
                    render_status="not_started",
                    source_path=self.source_file.name,
                    source_duration=self.mock_duration,
                )
                res = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
                self.assertFalse(res.authorized)
                self.assertTrue(
                    any("curadoria" in r.lower() or "schema" in r.lower() for r in res.reasons),
                    f"Falha ao reportar problema de curadoria para {status}: {res.reasons}",
                )

    # 3. Aprovação humana ausente ou não aprovada bloqueia.
    def test_03_human_decision_not_approved_blocks(self):
        for decision in ("pending", "rejected", "revise"):
            with self.subTest(human_decision=decision):
                plan = make_test_plan(
                    human_decision=decision,
                    render_status="not_started",
                    source_path=self.source_file.name,
                    source_duration=self.mock_duration,
                )
                res = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
                self.assertFalse(res.authorized)
                self.assertTrue(
                    any("humana" in r.lower() for r in res.reasons),
                    f"Deveria rejeitar decisão '{decision}': {res.reasons}",
                )

    # 4. Versão de aprovação diferente da versão atual bloqueia (stale approval).
    def test_04_human_approval_version_mismatch_blocks(self):
        plan = make_test_plan(
            version=2,
            human_approval_version=1,
            render_status="not_started",
            source_path=self.source_file.name,
            source_duration=self.mock_duration,
        )
        res = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
        self.assertFalse(res.authorized)
        self.assertTrue(
            any("obsoleta" in r.lower() or "versão" in r.lower() for r in res.reasons),
            f"Deveria detectar versão desatualizada: {res.reasons}",
        )

    # 5. Hash ausente, inválido ou desatualizado bloqueia.
    def test_05_missing_or_mismatched_hash_blocks(self):
        # Caso A: Hash nulo em repouso (válido no schema, capturado pelo Gatekeeper)
        plan_none = make_test_plan(
            render_status="not_started",
            source_path=self.source_file.name,
            source_duration=self.mock_duration,
        )
        plan_none["clips"][0]["approval_snapshot_sha256"] = None
        res_none = self.gatekeeper.verify_clip(plan_none, "clip-001", base_dir=self.base_dir)
        self.assertFalse(res_none.authorized)
        self.assertTrue(
            any("ausente no registro do corte" in r.lower() for r in res_none.reasons),
            f"Deveria falhar com aviso de hash ausente no Gatekeeper: {res_none.reasons}",
        )

        # Caso B: Hash divergente
        plan_diff = make_test_plan(
            approval_snapshot_sha256="0" * 64,
            render_status="not_started",
            source_path=self.source_file.name,
            source_duration=self.mock_duration,
        )
        res_diff = self.gatekeeper.verify_clip(plan_diff, "clip-001", base_dir=self.base_dir)
        self.assertFalse(res_diff.authorized)
        self.assertTrue(any("divergente" in r.lower() for r in res_diff.reasons))

    # 6. Alteração dos timecodes após a aprovação bloqueia.
    def test_06_timecode_alteration_after_approval_blocks(self):
        plan = make_test_plan(
            start_seconds=10.0,
            end_seconds=40.0,
            duration_seconds=30.0,
            source_path=self.source_file.name,
            source_duration=self.mock_duration,
        )
        # Snapshot original calculado para 10.0 -> 40.0
        # Altera timecode sem recomputar aprovação
        plan["clips"][0]["source_start_seconds"] = 12.0
        plan["clips"][0]["duration_seconds"] = 28.0

        res = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
        self.assertFalse(res.authorized)
        self.assertTrue(
            any("divergente" in r.lower() for r in res.reasons),
            f"Deveria acusar divergência no snapshot pós-alteração de timecode: {res.reasons}",
        )

    # 7. Alteração de qualquer campo material do corte bloqueia.
    def test_07_material_field_alteration_blocks(self):
        fields_to_test = [
            ("title", "Título Adulterado"),
            ("hook", "Gancho Modificado"),
            ("central_idea", "Nova Ideia"),
            ("development", "Novo Desenvolvimento"),
            ("ending", "Novo Final"),
            ("editorial_reason", "Nova Razão"),
            ("version", 2),
        ]
        for field_name, new_val in fields_to_test:
            with self.subTest(field=field_name):
                plan = make_test_plan(
                    source_path=self.source_file.name,
                    source_duration=self.mock_duration,
                )
                plan["clips"][0][field_name] = new_val
                # Se alterou a versão, ajusta human_approval_version para isolar o teste do hash
                if field_name == "version":
                    plan["clips"][0]["human_approval_version"] = new_val

                res = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
                self.assertFalse(res.authorized, f"Deveria bloquear alteração em '{field_name}'")
                self.assertTrue(any("divergente" in r.lower() for r in res.reasons))

    # 8. Mudança de estado operacional que não altera o conteúdo não invalida o snapshot.
    def test_08_operational_state_changes_do_not_invalidate_snapshot(self):
        plan = make_test_plan(
            render_status="not_started",
            source_path=self.source_file.name,
            source_duration=self.mock_duration,
        )
        clip = plan["clips"][0]
        initial_hash = clip["approval_snapshot_sha256"]

        # 1. Transição para 'queued'
        clip["render_status"] = "queued"
        self.assertEqual(calculate_approval_snapshot(plan, clip), initial_hash)
        res_queued = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
        self.assertTrue(res_queued.authorized)

        # 2. Transição para 'rendering'
        clip["render_status"] = "rendering"
        self.assertEqual(calculate_approval_snapshot(plan, clip), initial_hash)
        res_rendering = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
        self.assertTrue(res_rendering.authorized)

        # 3. Transição para 'passed' com render_path
        clip["render_status"] = "passed"
        clip["render_path"] = "renders/clip-001.mp4"
        self.assertEqual(calculate_approval_snapshot(plan, clip), initial_hash)
        res_passed = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
        self.assertTrue(res_passed.authorized)

        # 4. Adição de preview_path
        clip["preview_path"] = "previews/clip-001.mp4"
        self.assertEqual(calculate_approval_snapshot(plan, clip), initial_hash)
        res_preview = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
        self.assertTrue(res_preview.authorized)

    # 9. Timecodes negativos, invertidos, fora da duração da fonte ou duração inconsistente bloqueiam.
    def test_09_invalid_timecodes_block(self):
        # Subcenário A: Timecode negativo
        with self.subTest(case="negative_start"):
            plan = make_test_plan(
                start_seconds=-5.0,
                source_path=self.source_file.name,
                source_duration=self.mock_duration,
            )
            res = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
            self.assertFalse(res.authorized)
            self.assertTrue(any("schema" in r.lower() or "inválido" in r.lower() for r in res.reasons))

        # Subcenário B: Timecodes invertidos (start >= end)
        with self.subTest(case="inverted_timecodes"):
            plan = make_test_plan(
                start_seconds=50.0,
                end_seconds=40.0,
                duration_seconds=10.0,
                source_path=self.source_file.name,
                source_duration=self.mock_duration,
            )
            res = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
            self.assertFalse(res.authorized)
            self.assertTrue(any("invertidos" in r.lower() for r in res.reasons))

        # Subcenário C: Limite ultrapassa duração da fonte (end > media_duration)
        with self.subTest(case="exceeds_source_duration"):
            plan = make_test_plan(
                start_seconds=250.0,
                end_seconds=350.0,  # Fonte tem 300.0s
                duration_seconds=100.0,
                source_path=self.source_file.name,
                source_duration=self.mock_duration,
            )
            res = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
            self.assertFalse(res.authorized)
            self.assertTrue(any("ultrapassa" in r.lower() or "excede" in r.lower() for r in res.reasons))

        # Subcenário D: Duração declarada incoerente com límites
        with self.subTest(case="incoherent_duration"):
            plan = make_test_plan(
                start_seconds=10.0,
                end_seconds=40.0,
                duration_seconds=50.0,  # Esperado: 30.0s
                source_path=self.source_file.name,
                source_duration=self.mock_duration,
            )
            res = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
            self.assertFalse(res.authorized)
            self.assertTrue(any("incoerente" in r.lower() for r in res.reasons))

    # 10. Fonte inexistente ou metadados impossíveis de verificar bloqueiam (fail-closed).
    def test_10_missing_source_or_probe_failure_blocks(self):
        # Subcenário A: Arquivo não existe no disco
        with self.subTest(case="missing_file"):
            plan = make_test_plan(
                source_path="nonexistent_video_file.mp4",
                source_duration=self.mock_duration,
            )
            res = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
            self.assertFalse(res.authorized)
            self.assertTrue(any("impossível verificar" in r.lower() or "não encontrado" in r.lower() for r in res.reasons))

        # Subcenário B: Prober lança erro de parsing/execução
        with self.subTest(case="probe_error"):
            def broken_prober(p):
                raise MediaProbeError("Arquivo de mídia corrompido ou ffprobe falhou")

            failing_gk = Gatekeeper(media_prober=broken_prober)
            plan = make_test_plan(
                source_path=self.source_file.name,
                source_duration=self.mock_duration,
            )
            res = failing_gk.verify_clip(plan, "clip-001", base_dir=self.base_dir)
            self.assertFalse(res.authorized)
            self.assertTrue(any("impossível verificar" in r.lower() for r in res.reasons))

    # 11. Um plano inválido pelo schema nunca passa pelo Gatekeeper.
    def test_11_schema_invalid_plan_never_passes(self):
        # Remove campo obrigatório no nível raiz (ex: duration_policy)
        plan = make_test_plan(
            source_path=self.source_file.name,
            source_duration=self.mock_duration,
        )
        del plan["duration_policy"]
        res = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
        self.assertFalse(res.authorized)
        self.assertFalse(res.evidence.get("schema_valid", True))
        self.assertTrue(any("schema" in r.lower() for r in res.reasons))

    # 12. A interface de linha de comando (CLI) retorna códigos de saída e saídas esperadas.
    def test_12_cli_interface_returns_correct_exit_codes(self):
        plan_file = self.base_dir / "edit-plan.json"

        # Caso A: Plano válido e aprovado -> exit code 0
        plan = make_test_plan(
            source_path=self.source_file.name,
            source_duration=self.mock_duration,
        )
        plan_file.write_text(json.dumps(plan), encoding="utf-8")

        stdout_buf = io.StringIO()
        old_stdout = sys.stdout
        try:
            sys.stdout = stdout_buf
            code_success = cli_main(
                [
                    "--plan", str(plan_file),
                    "--clip-id", "clip-001",
                    "--base-dir", str(self.base_dir),
                ],
                gatekeeper=self.gatekeeper,
            )
        finally:
            sys.stdout = old_stdout

        self.assertEqual(code_success, 0)
        self.assertIn("[AUTORIZADO]", stdout_buf.getvalue())

        # Caso B: Bloqueio semântico (curadoria pendente) -> exit code 1
        plan["clips"][0]["human_decision"] = "pending"
        plan["clips"][0]["render_status"] = "not_started"
        plan_file.write_text(json.dumps(plan), encoding="utf-8")

        stdout_buf = io.StringIO()
        try:
            sys.stdout = stdout_buf
            code_blocked = cli_main(
                [
                    "--plan", str(plan_file),
                    "--clip-id", "clip-001",
                    "--base-dir", str(self.base_dir),
                ],
                gatekeeper=self.gatekeeper,
            )
        finally:
            sys.stdout = old_stdout

        self.assertEqual(code_blocked, 1)
        self.assertIn("[BLOQUEADO]", stdout_buf.getvalue())

        # Caso C: Arquivo inexistente -> exit code 2
        stderr_buf = io.StringIO()
        old_stderr = sys.stderr
        try:
            sys.stderr = stderr_buf
            code_err = cli_main(
                [
                    "--plan", str(self.base_dir / "arquivo_fantasma.json"),
                    "--clip-id", "clip-001",
                ],
                gatekeeper=self.gatekeeper,
            )
        finally:
            sys.stderr = old_stderr
        self.assertEqual(code_err, 2)

        # Caso D: Opção --compute-snapshot -> exit code 0
        stdout_buf = io.StringIO()
        try:
            sys.stdout = stdout_buf
            code_calc = cli_main(
                [
                    "--plan", str(plan_file),
                    "--clip-id", "clip-001",
                    "--compute-snapshot",
                ],
                gatekeeper=self.gatekeeper,
            )
        finally:
            sys.stdout = old_stdout
        self.assertEqual(code_calc, 0)
        output_hash = stdout_buf.getvalue().strip()
        self.assertEqual(len(output_hash), 64)

        # Caso E: Opção --json
        stdout_buf = io.StringIO()
        try:
            sys.stdout = stdout_buf
            code_json = cli_main(
                [
                    "--plan", str(plan_file),
                    "--clip-id", "clip-001",
                    "--base-dir", str(self.base_dir),
                    "--json",
                ],
                gatekeeper=self.gatekeeper,
            )
        finally:
            sys.stdout = old_stdout
        self.assertEqual(code_json, 1)
        json_output = json.loads(stdout_buf.getvalue())
        self.assertIn("authorized", json_output)
        self.assertFalse(json_output["authorized"])
        self.assertEqual(json_output["clip_id"], "clip-001")

        # Caso F: Opção --json para plano autorizado -> exit code 0
        plan_auth = make_test_plan(
            source_path=self.source_file.name,
            source_duration=self.mock_duration,
        )
        plan_file.write_text(json.dumps(plan_auth), encoding="utf-8")
        stdout_buf = io.StringIO()
        try:
            sys.stdout = stdout_buf
            code_auth_json = cli_main(
                [
                    "--plan", str(plan_file),
                    "--clip-id", "clip-001",
                    "--base-dir", str(self.base_dir),
                    "--json",
                ],
                gatekeeper=self.gatekeeper,
            )
        finally:
            sys.stdout = old_stdout
        self.assertEqual(code_auth_json, 0)
        auth_json_output = json.loads(stdout_buf.getvalue())
        self.assertTrue(auth_json_output["authorized"])
        self.assertEqual(auth_json_output["clip_id"], "clip-001")

    # 13. Rejeição fail-closed para IDs duplicados no mesmo plano
    def test_13_duplicate_clip_id_blocks(self):
        plan = make_test_plan(
            source_path=self.source_file.name,
            source_duration=self.mock_duration,
        )
        # Clona o corte com o mesmo ID
        duplicate_clip = dict(plan["clips"][0])
        plan["clips"].append(duplicate_clip)

        res = self.gatekeeper.verify_clip(plan, "clip-001", base_dir=self.base_dir)
        self.assertFalse(res.authorized)
        self.assertTrue(
            any("ambíguo" in r.lower() or "ambiguo" in r.lower() for r in res.reasons),
            f"Deveria acusar duplicidade/ambiguidade de ID: {res.reasons}",
        )

    # 14. Busca por clip_id inexistente bloqueia
    def test_14_nonexistent_clip_id_blocks(self):
        plan = make_test_plan(
            source_path=self.source_file.name,
            source_duration=self.mock_duration,
        )
        res = self.gatekeeper.verify_clip(plan, "clip-999-fantasma", base_dir=self.base_dir)
        self.assertFalse(res.authorized)
        self.assertTrue(any("não encontrado" in r.lower() for r in res.reasons))

    # 15. Conformidade da política de duração bounded
    def test_15_bounded_duration_policy_enforcement(self):
        # Subcenário A: Duração inferior ao min_seconds
        plan_short = make_test_plan(
            start_seconds=10.0,
            end_seconds=25.0,
            duration_seconds=15.0,
            source_path=self.source_file.name,
            source_duration=self.mock_duration,
        )
        plan_short["duration_policy"] = {
            "mode": "bounded",
            "min_seconds": 20.0,
            "max_seconds": 60.0,
            "preferred_seconds": 30.0,
        }
        res_short = self.gatekeeper.verify_clip(plan_short, "clip-001", base_dir=self.base_dir)
        self.assertFalse(res_short.authorized)
        self.assertTrue(any("inferior ao limite mínimo" in r.lower() for r in res_short.reasons))

        # Subcenário B: Duração superior ao max_seconds
        plan_long = make_test_plan(
            start_seconds=10.0,
            end_seconds=75.0,
            duration_seconds=65.0,
            source_path=self.source_file.name,
            source_duration=self.mock_duration,
        )
        plan_long["duration_policy"] = {
            "mode": "bounded",
            "min_seconds": 20.0,
            "max_seconds": 60.0,
            "preferred_seconds": 30.0,
        }
        res_long = self.gatekeeper.verify_clip(plan_long, "clip-001", base_dir=self.base_dir)
        self.assertFalse(res_long.authorized)
        self.assertTrue(any("superior ao limite máximo" in r.lower() for r in res_long.reasons))


class TestProbeMediaFile(unittest.TestCase):
    """Testes unitários isolados da função de produção probe_media_file com mocks."""

    def setUp(self):
        self.temp_file = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
        self.temp_file.write(b"dummy")
        self.temp_file.close()
        self.media_path = Path(self.temp_file.name)

    def tearDown(self):
        if self.media_path.is_file():
            self.media_path.unlink()

    @patch("subprocess.run")
    def test_probe_success(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps({
                "format": {"duration": "120.5"},
                "streams": [{"width": 1920, "height": 1080, "r_frame_rate": "30/1"}]
            }),
            stderr="",
        )
        meta = probe_media_file(self.media_path)
        self.assertEqual(meta.duration_seconds, 120.5)
        self.assertEqual(meta.fps, 30.0)
        self.assertEqual(meta.width, 1920)
        self.assertEqual(meta.height, 1080)

    @patch("subprocess.run")
    def test_probe_ffprobe_missing(self, mock_run):
        mock_run.side_effect = FileNotFoundError("ffprobe not found")
        with self.assertRaises(MediaProbeError) as ctx:
            probe_media_file(self.media_path)
        self.assertIn("ffprobe não encontrado", str(ctx.exception))

    @patch("subprocess.run")
    def test_probe_timeout(self, mock_run):
        mock_run.side_effect = subprocess.TimeoutExpired(cmd="ffprobe", timeout=10.0)
        with self.assertRaises(MediaProbeError) as ctx:
            probe_media_file(self.media_path)
        self.assertIn("excedeu o tempo limite", str(ctx.exception))

    @patch("subprocess.run")
    def test_probe_nonzero_exit(self, mock_run):
        mock_run.return_value = MagicMock(returncode=1, stderr="Invalid data", stdout="")
        with self.assertRaises(MediaProbeError) as ctx:
            probe_media_file(self.media_path)
        self.assertIn("ffprobe falhou com código de saída 1", str(ctx.exception))

    @patch("subprocess.run")
    def test_probe_invalid_json(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout="not valid json", stderr="")
        with self.assertRaises(MediaProbeError) as ctx:
            probe_media_file(self.media_path)
        self.assertIn("não é JSON legível", str(ctx.exception))

    @patch("subprocess.run")
    def test_probe_missing_or_negative_duration(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps({"format": {"duration": "-5.0"}}),
            stderr=""
        )
        with self.assertRaises(MediaProbeError) as ctx:
            probe_media_file(self.media_path)
        self.assertIn("Duração inválida", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
