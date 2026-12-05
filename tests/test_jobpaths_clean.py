import json
from pathlib import Path

from clipforge import clean, jobpaths
from clipforge.jobpaths import work


def _legacy_job(tmp_path: Path) -> Path:
    job = tmp_path / "job"
    (job / "proxies").mkdir(parents=True)
    (job / "proxies" / "c-proxy.mp4").write_bytes(b"x" * 10)
    (job / "preview" / "c").mkdir(parents=True)
    (job / "preview" / "c" / "edl.json").write_text("{}", encoding="utf-8")
    (job / "preview" / "c" / "cut.mp4").write_bytes(b"y" * 10)
    (job / "renders" / "_tecnico").mkdir(parents=True)
    tech = job / "renders" / "_tecnico" / "c-v1.mp4"
    tech.write_bytes(b"z")
    (job / "renders" / "entrega-aaa").mkdir()
    (job / "renders" / "entrega-aaa" / "03 - T.mp4").write_bytes(b"z")
    (job / "audio.wav").write_bytes(b"a")
    (job / "backup-pre-x").mkdir()
    (job / "edit-plan.json").write_text(json.dumps({"render_path": str(tech)}), encoding="utf-8")
    return job


def test_work_uses_legacy_until_migrated(tmp_path):
    job = _legacy_job(tmp_path)
    assert work(job, "proxies") == job / "proxies"
    assert work(job, "renders-tecnico") == job / "renders" / "_tecnico"
    jobpaths.migrate(job)
    assert work(job, "proxies") == job / "_trabalho" / "proxies"
    assert (job / "_trabalho" / "proxies" / "c-proxy.mp4").is_file()
    assert (job / "entrega" / "03 - T.mp4").is_file()
    assert (job / "_trabalho" / "backups" / "backup-pre-x").is_dir()
    assert not (job / "renders").exists()
    plan = json.loads((job / "edit-plan.json").read_text(encoding="utf-8"))
    assert plan["render_path"] == str(job / "_trabalho" / "renders-tecnico" / "c-v1.mp4")


def test_clean_keeps_state_and_delivery(tmp_path):
    job = _legacy_job(tmp_path)
    jobpaths.migrate(job)
    res = clean.clean(job, keep_history=True)
    assert not res["failed"]
    assert (job / "_trabalho" / "preview" / "c" / "edl.json").is_file()
    assert not (job / "_trabalho" / "preview" / "c" / "cut.mp4").exists()
    assert not (job / "_trabalho" / "proxies").exists()
    assert (job / "entrega" / "03 - T.mp4").is_file()
    assert (job / "edit-plan.json").is_file()
