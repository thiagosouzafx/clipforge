import json
from types import SimpleNamespace

import pytest

from clipforge import curate, next as nxt
from clipforge.gatekeeper import editorial_digest
from clipforge.production import validate_highlights
from clipforge.review_batch import discard_clip
from tests.test_next_steps import make_job


def fixture_job(tmp_path, *, conflict=True):
    job = make_job(tmp_path)
    candidates = [{"title": "Antigo", "start": 10.0, "end": 60.0,
                   "central_idea": "antigo", "highlight": "reporter", "reviewer_id": "autor-antigo"}]
    if conflict:
        candidates.append({"title": "Atual", "start": 100.0, "end": 150.0,
                           "central_idea": "atual", "highlight": "reporter", "reviewer_id": "autor-atual"})
    result = curate.init(job, candidates, snap=False)
    assert result["ok"], result
    path = job / "edit-plan.json"
    plan = json.loads(path.read_text(encoding="utf-8"))
    old = plan["clips"][0]
    old.update(status="withdrawn", curation_status="rejected", human_decision="approved")
    path.write_text(json.dumps(plan), encoding="utf-8")
    return job, SimpleNamespace(job_dir=job, plan_path=path), old["id"]


def test_restore_replaced_highlight_keeps_both_and_unique_voices(tmp_path):
    job, service, cid = fixture_job(tmp_path)
    before = json.loads(service.plan_path.read_text(encoding="utf-8"))
    discard_clip(service, cid, undo=True)
    after = json.loads(service.plan_path.read_text(encoding="utf-8"))
    restored, current = after["clips"]
    assert restored.get("status") != "withdrawn"
    assert "highlight" not in restored
    assert current == before["clips"][1]
    assert restored["reviews"] == before["clips"][0]["reviews"]
    assert restored["source_start_seconds"] == before["clips"][0]["source_start_seconds"]
    assert restored["source_end_seconds"] == before["clips"][0]["source_end_seconds"]
    assert restored["human_decision"] == "pending"
    assert "reporter" in restored["human_editorial_approval"]["notes"]
    validate_highlights(after["clips"])
    # The repair is idempotent and does not invent human approval.
    discard_clip(service, cid, undo=True)
    assert json.loads(service.plan_path.read_text(encoding="utf-8")) == after


def test_restore_without_conflicting_voice_keeps_highlight(tmp_path):
    _, service, cid = fixture_job(tmp_path, conflict=False)
    discard_clip(service, cid, undo=True)
    restored = json.loads(service.plan_path.read_text(encoding="utf-8"))["clips"][0]
    assert restored["highlight"]["voice"] == "reporter"


def test_replacement_restoration_goes_to_creative_without_bc(tmp_path):
    job, service, cid = fixture_job(tmp_path)
    discard_clip(service, cid, undo=True)
    plan = json.loads(service.plan_path.read_text(encoding="utf-8"))
    old = plan["clips"][0]
    assert all(r["status"] != "rejeitar" for r in old["reviews"])
    role, need, _ = nxt.review_step(job, [old])
    assert role == "criativo"
    assert [clip["id"] for clip in need] == [cid]


def test_finalize_does_not_refresh_stale_human_editorial_digest(tmp_path):
    job, service, cid = fixture_job(tmp_path, conflict=False)
    discard_clip(service, cid, undo=True)
    plan = json.loads(service.plan_path.read_text(encoding="utf-8"))
    old = plan["clips"][0]
    old["human_editorial_approval"]["editorial_sha256"] = "f" * 64
    assert old["human_editorial_approval"]["editorial_sha256"] != editorial_digest(plan, old)
    service.plan_path.write_text(json.dumps(plan), encoding="utf-8")
    curate._finalize(job)
    after = json.loads(service.plan_path.read_text(encoding="utf-8"))["clips"][0]
    assert after["human_editorial_approval"]["editorial_sha256"] == "f" * 64
    assert after["curation_status"] != "passed"


def test_unrestored_duplicate_voices_still_fail(tmp_path):
    _, service, _ = fixture_job(tmp_path)
    plan = json.loads(service.plan_path.read_text(encoding="utf-8"))
    plan["clips"][0].pop("status")
    plan["clips"][0]["curation_status"] = "in_review"
    with pytest.raises(ValueError, match="vozes distintas"):
        validate_highlights(plan["clips"])
