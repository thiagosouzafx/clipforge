import json
from pathlib import Path
import tempfile
import unittest

from clipforge.alignment import (
    AlignmentRewriteError,
    align_words,
    apply_transcript_corrections,
    normalize_token,
)
from clipforge.evidence import apply_adjustments
from clipforge.gatekeeper import Gatekeeper, editorial_digest
from clipforge.production import adaptive_props, check_item, vertical_props
from clipforge.runtime import write_json
from clipforge.trim_review import confirm_applied


def _word(text: str, start: float, end: float, prob: float = 0.98) -> dict:
    return {
        "word": text,
        "start": start,
        "end": end,
        "probability": prob,
        "source_start": start,
        "source_end": end,
    }


class TestAlignment(unittest.TestCase):
    def test_normalize_token(self) -> None:
        self.assertEqual(normalize_token("Não!"), "nao")
        self.assertEqual(normalize_token("Clip-Forge,"), "clipforge")

    def test_exact_anchors_and_repeated_word_distinction(self) -> None:
        observed = [
            _word("Eu", 1.0, 1.2),
            _word("não", 1.25, 1.5),
            _word("disse", 1.55, 1.8),
            _word("que", 1.82, 1.98),
            _word("não", 2.0, 2.25),
            _word("ia", 2.3, 2.5),
        ]
        res = align_words(observed, "Eu não disse que não ia.", segment_id=3)
        self.assertTrue(res.word_timing_reliable)
        self.assertFalse(res.needs_review)
        self.assertEqual([t.status for t in res.tokens], ["exact"] * 6)
        self.assertEqual(res.tokens[1].start, 1.25)
        self.assertEqual(res.tokens[4].start, 2.0)

    def test_split_word_merge_inherits_compound_span(self) -> None:
        observed = [
            _word("Use", 0.0, 0.3),
            _word("o", 0.32, 0.42),
            _word("Clip", 0.45, 0.72),
            _word("Forge", 0.74, 1.10),
            _word("hoje", 1.15, 1.50),
        ]
        res = align_words(observed, "Use o ClipForge hoje", segment_id=1)
        self.assertTrue(res.word_timing_reliable)
        merged = res.tokens[2]
        self.assertEqual(merged.word, "ClipForge")
        self.assertEqual(merged.status, "merged")
        self.assertEqual(merged.start, 0.45)
        self.assertEqual(merged.end, 1.10)

    def test_one_to_one_substitution_inherits_timing(self) -> None:
        observed = [
            _word("Entrevista", 0.1, 0.6),
            _word("com", 0.65, 0.8),
            _word("Laudo", 0.85, 1.2),
            _word("Natal", 1.25, 1.75),
        ]
        res = align_words(observed, "Entrevista com Laudo Natel", segment_id=0)
        self.assertTrue(res.word_timing_reliable)
        self.assertEqual(res.tokens[3].status, "substituted")
        self.assertEqual((res.tokens[3].start, res.tokens[3].end), (1.25, 1.75))

    def test_ambiguous_repeat_and_insertion_flag_review(self) -> None:
        observed = [
            _word("Eu", 0.0, 0.2),
            _word("não", 0.25, 0.45),
            _word("não", 0.5, 0.7),
            _word("sabia", 0.75, 1.1),
        ]
        repeat_res = align_words(observed, "Eu não sabia", segment_id=2)
        self.assertTrue(repeat_res.needs_review)
        self.assertFalse(repeat_res.word_timing_reliable)
        self.assertEqual(repeat_res.review_items[0]["reason"], "ambiguous_repeat")

        ins_obs = [
            _word("Eu", 0.0, 0.2),
            _word("sabia", 0.25, 0.6),
            _word("disso", 0.65, 1.0),
        ]
        ins_res = align_words(ins_obs, "Eu nunca sabia disso", segment_id=4)
        self.assertTrue(ins_res.needs_review)
        self.assertEqual(ins_res.review_items[0]["reason"], "insertion_without_timing")

    def test_extensive_rewrite_raises_error(self) -> None:
        observed = [
            _word("Hoje", 0.0, 0.3),
            _word("vamos", 0.35, 0.7),
            _word("falar", 0.75, 1.1),
            _word("sobre", 1.15, 1.4),
            _word("disciplina", 1.45, 2.0),
        ]
        with self.assertRaises(AlignmentRewriteError):
            align_words(observed, "Completamente outro assunto aqui agora", segment_id=5)

    def test_apply_transcript_corrections_creates_backup_and_safe_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t_path = Path(tmp) / "transcript.json"
            original = {
                "language": "pt",
                "duration_seconds": 10.0,
                "segments": [
                    {
                        "id": 0,
                        "start": 0.0,
                        "end": 2.0,
                        "source_start": 0.0,
                        "source_end": 2.0,
                        "text": "O Clip Forge ajuda",
                        "words": [
                            _word("O", 0.0, 0.15),
                            _word("Clip", 0.2, 0.55),
                            _word("Forge", 0.58, 0.95),
                            _word("ajuda", 1.0, 1.5),
                        ],
                    },
                    {
                        "id": 1,
                        "start": 2.1,
                        "end": 4.0,
                        "source_start": 2.1,
                        "source_end": 4.0,
                        "text": "Eu disse tudo",
                        "words": [
                            _word("Eu", 2.1, 2.3),
                            _word("disse", 2.35, 2.7),
                            _word("tudo", 2.75, 3.2),
                        ],
                    },
                ],
            }
            write_json(t_path, original)
            report = apply_transcript_corrections(
                t_path,
                {0: "O ClipForge ajuda", 1: "Eu sempre disse tudo"},
            )
            self.assertEqual(report["status"], "needs_review")
            backup = t_path.with_name("transcript.original.json")
            self.assertTrue(backup.is_file())
            updated = json.loads(t_path.read_text(encoding="utf-8"))
            self.assertEqual(updated["segments"][0]["text"], "O ClipForge ajuda")
            self.assertEqual(len(updated["segments"][0]["words"]), 3)
            self.assertEqual(updated["segments"][0]["words"][1]["end"], 0.95)
            # Inserção incerta remove words para fallback limpo no nível do segmento
            self.assertEqual(updated["segments"][1]["text"], "Eu sempre disse tudo")
            self.assertEqual(updated["segments"][1]["words"], [])
            self.assertEqual(updated["segments"][1]["alignment_status"], "segment_only_review")


class TestSchemaEvidenceTrimAndProductionParity(unittest.TestCase):
    def _base_plan_and_transcript(self, root: Path) -> tuple[Path, Path]:
        source = root / "ep.mkv"
        source.write_bytes(b"video")
        transcript = {
            "language": "pt",
            "duration_seconds": 60.0,
            "segments": [
                {
                    "id": 2,
                    "start": 10.0,
                    "end": 18.0,
                    "source_start": 10.0,
                    "source_end": 18.0,
                    "text": "Eu não disse que não ia parar",
                    "words": [
                        _word("Eu", 10.1, 10.3),
                        _word("não", 10.4, 10.7),
                        _word("disse", 10.8, 11.2),
                        _word("que", 11.25, 11.45),
                        _word("não", 11.5, 11.8),
                        _word("ia", 11.85, 12.1),
                        _word("parar", 12.15, 12.8),
                    ],
                }
            ],
        }
        plan = {
            "schema_version": "2.1",
            "project_id": "test-captions-v2",
            "source": {"path": str(source), "duration_seconds": 60.0},
            "duration_policy": {
                "mode": "natural",
                "min_seconds": 5,
                "max_seconds": 90,
                "preferred_seconds": 30,
            },
            "clips": [
                {
                    "id": "clip-01",
                    "version": 1,
                    "title": "Persistência",
                    "hook": "Eu não disse",
                    "central_idea": "Persistir",
                    "development": "Sustenta a afirmação",
                    "ending": "Fecha o ponto",
                    "editorial_reason": "Clareza e ênfase",
                    "evidence": [],
                    "source_start_seconds": 10.0,
                    "source_end_seconds": 18.0,
                    "duration_seconds": 8.0,
                    "curation_status": "passed",
                    "human_decision": "pending",
                    "render_status": "not_started",
                    "reviews": [],
                    "presentation": {
                        "openingHook": {
                            "model": "podcast",
                            "lines": ["O SEGREDO DA VIRADA"],
                        },
                        "staticCameraX": 960.0,
                        "captionPreset": "stacked",
                        "captionConfig": {"accentColor": "#fb923c", "showPencilOutline": True},
                        "emphasisWords": [
                            {
                                "segmentId": 2,
                                "wordIndex": 1,
                                "word": "não",
                                "sourceStart": 10.4,
                                "role": "negation",
                            }
                        ],
                    },
                }
            ],
        }
        plan["clips"][0]["human_editorial_approval"] = {
            "version": 1,
            "editorial_sha256": editorial_digest(plan, plan["clips"][0]),
            "notes": "teste",
        }
        p_path = root / "edit-plan.json"
        t_path = root / "transcript.json"
        write_json(p_path, plan)
        write_json(t_path, transcript)
        return p_path, t_path

    def test_gatekeeper_schema_and_evidence_validate_emphasis_occurrence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p_path, t_path = self._base_plan_and_transcript(root)
            plan = json.loads(p_path.read_text(encoding="utf-8"))
            Gatekeeper().validator.validate(plan)

            # Alteração válida selecionando a segunda ocorrência de "não" (wordIndex 4)
            req_ok = root / "req_ok.json"
            write_json(
                req_ok,
                [
                    {
                        "id": "clip-01",
                        "expected_version": 1,
                        "presentation": {
                            **plan["clips"][0]["presentation"],
                            "captionPreset": "scatter",
                            "emphasisWords": [
                                {
                                    "segmentId": 2,
                                    "wordIndex": 4,
                                    "word": "não",
                                    "sourceStart": 11.5,
                                    "role": "negation",
                                }
                            ],
                        },
                    }
                ],
            )
            res = apply_adjustments(p_path, t_path, req_ok)
            self.assertEqual(res["status"], "executed")

            # Trocar sourceStart para apontar à ocorrência errada deve falhar
            req_bad = root / "req_bad.json"
            write_json(
                req_bad,
                [
                    {
                        "id": "clip-01",
                        "expected_version": 2,
                        "presentation": {
                            **plan["clips"][0]["presentation"],
                            "emphasisWords": [
                                {
                                    "segmentId": 2,
                                    "wordIndex": 4,
                                    "word": "não",
                                    "sourceStart": 10.4,
                                    "role": "negation",
                                }
                            ],
                        },
                    }
                ],
            )
            with self.assertRaisesRegex(ValueError, "sourceStart"):
                apply_adjustments(p_path, t_path, req_bad)

    def test_trim_confirm_filters_trimmed_emphasis_and_keeps_preset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p_path, t_path = self._base_plan_and_transcript(root)
            plan = json.loads(p_path.read_text(encoding="utf-8"))
            plan["clips"][0]["presentation"]["emphasisWords"].append(
                {
                    "segmentId": 2,
                    "wordIndex": 6,
                    "word": "parar",
                    "sourceStart": 12.15,
                    "role": "core",
                }
            )
            write_json(p_path, plan)

            # Aplica trim começando em 11.0 (corta fora o "não" em 10.4, mantém "parar" em 12.15)
            req = root / "trim.json"
            write_json(req, [{"id": "clip-01", "expected_version": 1, "start": 11.0, "end": 18.0}])
            apply_adjustments(p_path, t_path, req)
            confirm_applied(root, "Trim mantendo preset e filtrando ênfase fora do intervalo")

            updated = json.loads(p_path.read_text(encoding="utf-8"))
            pres = updated["clips"][0]["presentation"]
            self.assertEqual(pres["captionPreset"], "stacked")
            self.assertEqual(pres["captionConfig"]["accentColor"], "#fb923c")
            self.assertEqual([w["word"] for w in pres["emphasisWords"]], ["parar"])

    def test_production_props_and_check_item_enforce_caption_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p_path, _ = self._base_plan_and_transcript(root)
            plan = json.loads(p_path.read_text(encoding="utf-8"))
            clip = plan["clips"][0]
            v_props = vertical_props(clip)
            v_props["staticCameraX"] = clip["presentation"]["staticCameraX"]
            self.assertEqual(v_props["captionPreset"], "stacked")
            self.assertEqual(len(v_props["emphasisWords"]), 1)
            check_item(clip, {"props": v_props})

            bad_props = dict(v_props, captionPreset="karaoke-rise")
            with self.assertRaisesRegex(ValueError, "captionPreset"):
                check_item(clip, {"props": bad_props})

            a_props = adaptive_props(
                clip,
                [
                    {
                        "startFrame": 0,
                        "endFrame": 240,
                        "sourceShotType": "guest_closeup",
                        "activeSpeaker": "guest",
                        "cameraX": 960.0,
                    }
                ],
            )
            self.assertEqual(a_props["captionPreset"], "stacked")
            self.assertEqual(a_props["emphasisWords"], clip["presentation"]["emphasisWords"])


if __name__ == "__main__":
    unittest.main()
