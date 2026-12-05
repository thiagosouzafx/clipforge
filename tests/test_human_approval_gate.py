"""Testes automatizados da barreira de aprovação humana e curadoria no edit-plan.schema.json.

Garante que nenhum corte possa entrar em estados de produção ('queued', 'rendering', 'passed')
sem que ambos os portões sejam estritamente satisfeitos:
1. Curadoria multiagente concluída e aprovada ('curation_status: passed').
2. Aprovação humana explícita ('human_decision: approved') com versão de aprovação válida ('human_approval_version').
3. Snapshot criptográfico da aprovação ('approval_snapshot_sha256') obrigatório para queued, rendering e passed.
4. Caminho de renderização final ('render_path') obrigatório e preenchido para passed.
"""

import json
from pathlib import Path
import unittest

from jsonschema import Draft202012Validator, ValidationError

SCHEMA_PATH = (
    Path(__file__).resolve().parent.parent
    / "clipforge"
    / "schemas"
    / "edit-plan.schema.json"
)


def load_validator() -> Draft202012Validator:
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        schema = json.load(f)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


_DEFAULT = object()


def make_minimal_plan(
    human_decision: str,
    render_status: str,
    human_approval_version: int | None = None,
    curation_status: str = "passed",
    approval_snapshot_sha256: str | None = _DEFAULT,
    render_path: str | None = _DEFAULT,
) -> dict:
    """Gera uma fixture mínima válida de edit-plan para testes de contrato."""
    reviews = []
    if curation_status == "passed":
        # Quando curation_status == 'passed', o schema exige reviews A, B e C com status passa
        reviews = [
            {
                "candidate_id": "clip-001",
                "candidate_version": 1,
                "reviewer_id": "subagent-rev-a",
                "role": "A",
                "status": "passa",
                "blind_first_round": True,
                "criteria": [],
                "critical_blockers": [],
                "unverified_claims": [],
                "notes": ["Aprovado na rubrica completa."],
            },
            {
                "candidate_id": "clip-001",
                "candidate_version": 1,
                "reviewer_id": "subagent-rev-b",
                "role": "B",
                "status": "passa",
                "blind_first_round": True,
                "criteria": [],
                "critical_blockers": [],
                "unverified_claims": [],
                "notes": ["Auditoria crítica cega sem objeções."],
            },
            {
                "candidate_id": "clip-001",
                "candidate_version": 1,
                "reviewer_id": "subagent-rev-c",
                "role": "C",
                "status": "passa",
                "blind_first_round": True,
                "criteria": [],
                "critical_blockers": [],
                "unverified_claims": [],
                "notes": ["Contexto e bordas íntegros."],
            },
        ]
    elif curation_status in ("rejected", "blocked"):
        reviews = [
            {
                "candidate_id": "clip-001",
                "candidate_version": 1,
                "reviewer_id": "subagent-rev-b",
                "role": "B",
                "status": "rejeitar" if curation_status == "rejected" else "blocked",
                "blind_first_round": True,
                "criteria": [],
                "critical_blockers": ["inversao_de_sentido"],
                "unverified_claims": [],
                "notes": ["Objeção impeditiva encontrada."],
            }
        ]
    elif curation_status == "revise":
        reviews = [
            {
                "candidate_id": "clip-001",
                "candidate_version": 1,
                "reviewer_id": "subagent-rev-c",
                "role": "C",
                "status": "revisar",
                "blind_first_round": True,
                "criteria": [],
                "critical_blockers": [],
                "unverified_claims": [],
                "notes": ["Ajustar timestamp final."],
            }
        ]
    elif curation_status in ("discovered", "in_review"):
        reviews = []

    # Determinar defaults para campos condicionais de renderização
    if approval_snapshot_sha256 is _DEFAULT:
        if render_status in ("queued", "rendering", "passed"):
            resolved_sha = "a" * 64
        else:
            resolved_sha = None
    else:
        resolved_sha = approval_snapshot_sha256

    if render_path is _DEFAULT:
        if render_status == "passed":
            resolved_render_path = "renders/clip-001.mp4"
        else:
            resolved_render_path = None
    else:
        resolved_render_path = render_path

    clip = {
        "id": "clip-001",
        "version": 1,
        "title": "Corte de Teste Editorial",
        "source_start_seconds": 15.0,
        "source_end_seconds": 45.0,
        "duration_seconds": 30.0,
        "hook": "Primeira frase com gancho",
        "central_idea": "Ideia central verificada",
        "development": "Desenvolvimento do raciocínio",
        "ending": "Conclusão natural",
        "editorial_reason": "Justificativa editorial baseada na gravação",
        "evidence": [
            {
                "start_seconds": 15.0,
                "end_seconds": 45.0,
                "quote": "Transcrição exata do trecho na fonte.",
                "source_type": "transcript",
            }
        ],
        "reviews": reviews,
        "curation_status": curation_status,
        "human_decision": human_decision,
        "human_approval_version": human_approval_version,
        "render_status": render_status,
        "approval_snapshot_sha256": resolved_sha,
        "render_path": resolved_render_path,
    }

    # Caminho portável relativo entre sistemas operacionais e drives
    portable_sample_path = (Path("tests") / "fixtures" / "sample.mp4").as_posix()

    return {
        "schema_version": "2.0",
        "project_id": "job-test-gate",
        "source": {
            "path": portable_sample_path,
            "duration_seconds": 300.0,
        },
        "duration_policy": {
            "mode": "natural",
            "min_seconds": None,
            "max_seconds": None,
            "preferred_seconds": None,
        },
        "clips": [clip],
    }


class TestHumanApprovalGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validator = load_validator()

    def test_1_pending_queued_is_rejected(self):
        """1. Corte pendente com renderização 'queued': deve ser rejeitado."""
        plan = make_minimal_plan(human_decision="pending", render_status="queued")
        with self.assertRaises(ValidationError) as ctx:
            self.validator.validate(plan)
        self.assertIn("approved", str(ctx.exception) + str(ctx.exception.context))

    def test_2_pending_rendering_is_rejected(self):
        """2. Corte pendente com renderização 'rendering': deve ser rejeitado."""
        plan = make_minimal_plan(human_decision="pending", render_status="rendering")
        with self.assertRaises(ValidationError) as ctx:
            self.validator.validate(plan)
        self.assertIn("approved", str(ctx.exception) + str(ctx.exception.context))

    def test_3_pending_passed_is_rejected(self):
        """3. Corte pendente com renderização 'passed': deve ser rejeitado."""
        plan = make_minimal_plan(human_decision="pending", render_status="passed")
        with self.assertRaises(ValidationError) as ctx:
            self.validator.validate(plan)
        self.assertIn("approved", str(ctx.exception) + str(ctx.exception.context))

    def test_4_approved_without_approval_version_in_render_state_is_rejected(self):
        """4. Corte aprovado sem human_approval_version tentando renderizar: deve falhar."""
        for state in ("queued", "rendering", "passed"):
            with self.subTest(render_status=state):
                plan = make_minimal_plan(
                    human_decision="approved",
                    render_status=state,
                    human_approval_version=None,
                )
                with self.assertRaises(ValidationError):
                    self.validator.validate(plan)

    def test_5_approved_with_valid_version_and_allowed_render_status_is_accepted(self):
        """5. Corte aprovado com human_approval_version válido em queued/rendering/passed: deve passar."""
        for state in ("queued", "rendering", "passed"):
            with self.subTest(render_status=state):
                plan = make_minimal_plan(
                    human_decision="approved",
                    render_status=state,
                    human_approval_version=1,
                    curation_status="passed",
                )
                self.assertIsNone(self.validator.validate(plan))

    def test_6_pending_without_rendering_is_accepted(self):
        """6. Corte com decisão humana 'pending' em repouso (not_started) sem aprovação: deve ser aceito."""
        plan = make_minimal_plan(
            human_decision="pending",
            render_status="not_started",
            human_approval_version=None,
        )
        self.assertIsNone(self.validator.validate(plan))

    def test_7_rejected_without_rendering_is_accepted(self):
        """7. Corte com decisão humana 'rejected' em repouso (not_started): deve ser aceito."""
        plan = make_minimal_plan(
            human_decision="rejected",
            render_status="not_started",
            human_approval_version=None,
            curation_status="passed",
        )
        self.assertIsNone(self.validator.validate(plan))

    def test_8_rejected_curation_remains_representable(self):
        """8. Corte rejeitado ou bloqueado pela curadoria em repouso deve ser representável."""
        plan_rejected = make_minimal_plan(
            human_decision="rejected",
            render_status="not_started",
            curation_status="rejected",
        )
        self.assertIsNone(self.validator.validate(plan_rejected))

        plan_blocked = make_minimal_plan(
            human_decision="pending",
            render_status="blocked",
            curation_status="blocked",
        )
        self.assertIsNone(self.validator.validate(plan_blocked))

    def test_9_rejected_or_revise_cannot_render(self):
        """9. Decisão humana 'rejected' ou 'revise' com renderização ativa deve falhar."""
        for decision in ("rejected", "revise"):
            for state in ("queued", "rendering", "passed"):
                with self.subTest(decision=decision, render_status=state):
                    plan = make_minimal_plan(
                        human_decision=decision,
                        render_status=state,
                        human_approval_version=1,
                        curation_status="passed",
                    )
                    with self.assertRaises(ValidationError):
                        self.validator.validate(plan)

    def test_10_rejected_curation_with_approved_human_cannot_render(self):
        """10. curation_status: rejected com human_decision: approved não pode renderizar."""
        for state in ("queued", "rendering", "passed"):
            with self.subTest(render_status=state):
                plan = make_minimal_plan(
                    human_decision="approved",
                    render_status=state,
                    human_approval_version=1,
                    curation_status="rejected",
                )
                with self.assertRaises(ValidationError) as ctx:
                    self.validator.validate(plan)
                self.assertIn("passed", str(ctx.exception) + str(ctx.exception.context))

    def test_11_in_review_curation_with_approved_human_cannot_render(self):
        """11. curation_status: in_review com human_decision: approved não pode renderizar."""
        for state in ("queued", "rendering", "passed"):
            with self.subTest(render_status=state):
                plan = make_minimal_plan(
                    human_decision="approved",
                    render_status=state,
                    human_approval_version=1,
                    curation_status="in_review",
                )
                with self.assertRaises(ValidationError) as ctx:
                    self.validator.validate(plan)
                self.assertIn("passed", str(ctx.exception) + str(ctx.exception.context))

    def test_12_discovered_curation_with_approved_human_cannot_render(self):
        """12. curation_status: discovered com human_decision: approved não pode renderizar."""
        for state in ("queued", "rendering", "passed"):
            with self.subTest(render_status=state):
                plan = make_minimal_plan(
                    human_decision="approved",
                    render_status=state,
                    human_approval_version=1,
                    curation_status="discovered",
                )
                with self.assertRaises(ValidationError) as ctx:
                    self.validator.validate(plan)
                self.assertIn("passed", str(ctx.exception) + str(ctx.exception.context))

    def test_13_revise_curation_with_approved_human_cannot_render(self):
        """13. curation_status: revise com human_decision: approved não pode renderizar."""
        for state in ("queued", "rendering", "passed"):
            with self.subTest(render_status=state):
                plan = make_minimal_plan(
                    human_decision="approved",
                    render_status=state,
                    human_approval_version=1,
                    curation_status="revise",
                )
                with self.assertRaises(ValidationError) as ctx:
                    self.validator.validate(plan)
                self.assertIn("passed", str(ctx.exception) + str(ctx.exception.context))

    def test_14_positive_curation_states_at_rest_are_accepted(self):
        """14. Estados legítimos de curadoria em repouso (not_started) devem ser aceitos."""
        cases = [
            ("discovered", "pending"),
            ("in_review", "pending"),
            ("revise", "revise"),
            ("passed", "pending"),
        ]
        for cur_status, hum_dec in cases:
            with self.subTest(curation_status=cur_status, human_decision=hum_dec):
                plan = make_minimal_plan(
                    human_decision=hum_dec,
                    render_status="not_started",
                    curation_status=cur_status,
                )
                self.assertIsNone(self.validator.validate(plan))

    def test_15_render_failure_and_blocked_states_remain_representable(self):
        """15. Falhas de renderização ('failed') e bloqueios operacionais ('blocked') são representáveis."""
        plan_failed = make_minimal_plan(
            human_decision="approved",
            render_status="failed",
            human_approval_version=1,
            curation_status="passed",
        )
        self.assertIsNone(self.validator.validate(plan_failed))

        plan_blocked_approved = make_minimal_plan(
            human_decision="approved",
            render_status="blocked",
            human_approval_version=1,
            curation_status="passed",
        )
        self.assertIsNone(self.validator.validate(plan_blocked_approved))

    def test_16_render_states_require_approval_snapshot_sha256(self):
        """16. queued, rendering e passed exigem approval_snapshot_sha256 válido."""
        for state in ("queued", "rendering", "passed"):
            with self.subTest(render_status=state, case="missing"):
                plan = make_minimal_plan(
                    human_decision="approved",
                    render_status=state,
                    human_approval_version=1,
                    approval_snapshot_sha256=None,
                )
                with self.assertRaises(ValidationError):
                    self.validator.validate(plan)

            with self.subTest(render_status=state, case="invalid_hex"):
                plan = make_minimal_plan(
                    human_decision="approved",
                    render_status=state,
                    human_approval_version=1,
                    approval_snapshot_sha256="not_a_valid_sha256",
                )
                with self.assertRaises(ValidationError):
                    self.validator.validate(plan)

    def test_17_render_passed_requires_render_path(self):
        """17. render_status == 'passed' exige render_path não nulo e preenchido."""
        plan_null_path = make_minimal_plan(
            human_decision="approved",
            render_status="passed",
            human_approval_version=1,
            render_path=None,
        )
        with self.assertRaises(ValidationError):
            self.validator.validate(plan_null_path)

        plan_empty_path = make_minimal_plan(
            human_decision="approved",
            render_status="passed",
            human_approval_version=1,
            render_path="",
        )
        with self.assertRaises(ValidationError):
            self.validator.validate(plan_empty_path)

    def test_18_review_with_structured_criteria_and_claims_validates(self):
        """18. Verifica se reviews com criteria detalhados, unverified_claims e nao_verificado_lote passam na validação."""
        plan = make_minimal_plan(
            human_decision="approved",
            render_status="passed",
            human_approval_version=1,
            curation_status="passed",
        )
        plan["clips"][0]["reviews"][0]["criteria"] = [
            {
                "id": "context_independence",
                "status": "passa",
                "evidence": [
                    {
                        "start_seconds": 15.0,
                        "end_seconds": 25.0,
                        "quote": "Evidência citada",
                        "source_type": "transcript",
                    }
                ],
                "reason": "Totalmente autônomo.",
                "suggested_fix": None,
            },
            {
                "id": "singularidade_lote",
                "status": "nao_verificado_lote",
                "evidence": [],
                "reason": "Visão isolada do candidato sem visão de lote completo.",
                "suggested_fix": None,
            },
        ]
        plan["clips"][0]["reviews"][0]["unverified_claims"] = ["afirmação externa sem checagem"]
        self.assertIsNone(self.validator.validate(plan))

    def test_19_standalone_subagent_review_payload_validates(self):
        """19. Valida que o payload gerado por um subagente independente valida isoladamente contra $defs/review."""
        from referencing import Registry, Resource
        schema = self.validator.schema
        resource = Resource.from_contents(schema)
        registry = Registry().with_resource(schema["$id"], resource)

        review_schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$ref": "https://clipforge.local/schemas/edit-plan.schema.json#/$defs/review"
        }
        subagent_validator = Draft202012Validator(review_schema, registry=registry)

        subagent_output = {
            "candidate_id": "clip-001",
            "candidate_version": 1,
            "reviewer_id": "subagent-rev-a",
            "role": "A",
            "status": "revisar",
            "blind_first_round": True,
            "criteria": [
                {
                    "id": "context_independence",
                    "status": "revisar",
                    "evidence": [{"start_seconds": 128.4, "end_seconds": 134.2, "quote": "..."}],
                    "reason": "A resposta depende da pergunta imediatamente anterior.",
                    "suggested_fix": {"start_seconds": 122.0, "end_seconds": 164.2}
                }
            ],
            "critical_blockers": ["context_independence"],
            "unverified_claims": [],
            "notes": ["Observação do revisor"],
            "artifact_path": None
        }
        self.assertIsNone(subagent_validator.validate(subagent_output))


if __name__ == "__main__":
    unittest.main()
