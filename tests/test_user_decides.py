"""Quem decide o que vai é o usuário: rejeitados pela curadoria ficam visíveis e voltam ao lote pelo painel."""

import json
from pathlib import Path
from types import SimpleNamespace

from clipforge import curate, hardware, next as nxt
from clipforge.gatekeeper import Gatekeeper
from clipforge.production import cover_frame
from clipforge.review_batch import consolidated_status, discard_clip
from tests.test_next_steps import make_job

COPY = ["Tem dias em que parece que tudo o que você construiu escorregou das mãos e afundou num rio fundo, "
        "longe de qualquer chance de voltar.",
        "Obedecer mesmo sem entender pode ser o gesto que faz o que parecia perdido subir de novo à "
        "superfície. Assista ao episodio completo no Youtube (link na bio)"]


def test_rejected_clip_is_visible_and_user_can_bring_it_back(tmp_path):
    job = make_job(tmp_path)
    curate.briefing(job, {"objetivo": "reels", "publico": "igreja", "quantidade": None, "duracao": {"modo": "natural"},
                          "edicao": "natural", "modelo_hook": "minimal", "rotulo": ""})
    cands = [{"title": "Esperança que volta", "start": 10.0, "end": 60.0, "central_idea": "esperança", "reviewer_id": "a1"},
             {"title": "O machado flutua", "start": 100.0, "end": 150.0, "central_idea": "obediência", "reviewer_id": "a1"}]
    a_id, r_id = curate.init(job, cands, snap=False)["created"]
    curate.review(job, "B", "b1", [{"id": a_id, "status": "passa", "note": "ok"},
                                   {"id": r_id, "status": "rejeitar", "note": "tema"}])
    plan_path = job / "edit-plan.json"
    clip = next(c for c in json.loads(plan_path.read_text(encoding="utf-8"))["clips"] if c["id"] == r_id)
    assert consolidated_status(clip, {}) == "rejeitado"  # aparece no painel, não some

    discard_clip(SimpleNamespace(plan_path=plan_path), r_id, undo=True)  # "Restaurar" no painel
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    Gatekeeper().validator.validate(plan)
    clip = next(c for c in plan["clips"] if c["id"] == r_id)
    assert clip["curation_status"] == "in_review" and clip["human_editorial_approval"]["notes"]
    assert nxt.user_restored(clip)

    # B/C não votam de novo no corte trazido de volta; o C só vê o outro.
    out = nxt.instructions(nxt.detect(job), job)
    assert out["step"] == "revisão C" and out["clips"] == [a_id]
    curate.review(job, "C", "c1", [{"id": a_id, "status": "passa", "note": "ok"}])
    out = nxt.instructions(nxt.detect(job), job)
    assert out["step"] == "criativo" and set(out["clips"]) == {a_id, r_id}
    items = [{"id": cid, "hook_lines": ["A ESPERANÇA", "VOLTA"], "accent_line": 1, "cover_at": 1.0,
              "emphasis": [{"word": "esperança", "near": t + 2}, {"word": "desistiu", "near": t + 3}],
              "social_copy": COPY} for cid, t in ((a_id, 10), (r_id, 100))]
    res = curate.creative(job, items)
    assert res["ok"], res
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert {c["id"] for c in plan["clips"] if c.get("curation_status") == "passed"} == {a_id, r_id}
    assert nxt.validate(job)["ok"]


def test_prompts_and_skill_forbid_topic_filtering():
    root = Path(__file__).resolve().parents[1]
    for name in ("A.md", "B.md", "C.md", "autor.md", "criativo.md"):
        text = (root / "clipforge/prompt_templates" / name).read_text(encoding="utf-8")
        assert "Sem filtro de tema" in text and "quem decide é o usuário" in text, name
    skill = (root / "skill/clipforge/SKILL.md").read_text(encoding="utf-8")
    assert "## Quem decide é o usuário" in skill


def test_render_encoder_prefers_tested_gpu(monkeypatch):
    monkeypatch.setattr(hardware, "remotion_gpu_encode", lambda ws=None: True)
    flags = hardware.remotion_quality_flags()
    assert "--hardware-acceleration=required" in flags and not any(f.startswith("--crf") for f in flags)
    assert "gpu" in hardware.export_signature()
    monkeypatch.setattr(hardware, "remotion_gpu_encode", lambda ws=None: False)
    flags = hardware.remotion_quality_flags()
    assert "--x264-preset=veryfast" in flags and "--crf=16" in flags and "--jpeg-quality=95" in flags
    assert not any(f.startswith("--crf") or f.startswith("--x264") for f in hardware.remotion_quality_flags(encoder=False))


def test_cover_frame_defaults_and_bounds():
    assert cover_frame({"coverFrame": 560}, 54.6) == 560
    assert cover_frame({}, 54.6) == 45
    assert cover_frame({"coverFrame": 99999}, 10.0) == 299


def test_schema_accepts_zoom_effects(tmp_path):
    job = make_job(tmp_path)
    curate.init(job, [{"title": "Esperança que volta", "start": 10.0, "end": 60.0, "central_idea": "esperança",
                       "reviewer_id": "a1"}], snap=False)
    plan = json.loads((job / "edit-plan.json").read_text(encoding="utf-8"))
    look = {"effect": "entrada", "inMs": 300, "easing": "elastico"}
    plan["clips"][0].setdefault("presentation", {}).update(
        zoom={"mode": "marked", "anchor": "face", "intensity": 12, "curve": "suave", **look},
        zoomSegments=[{"sourceStart": 12.0, "sourceEnd": 14.0, "effect": "impacto"}])
    Gatekeeper().validator.validate(plan)
