"""Render sem retrabalho: chave por dados, render antigo aproveitado, trava que se limpa, novas tentativas,
temporários por job, ajuste técnico que mantém a aprovação, capa que faltava e link do painel."""

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from clipforge import clip_editor as ce
from clipforge import production as prod
from clipforge.runtime import file_sha256, operation_lock, pid_alive, read_json, stale_lock, write_json
from tests.test_settings_transfer import CID, _clip, _job


# ---------------------------------------------------------------- 1. cache por dados

def test_render_key_ignores_media_paths_and_code():
    item = {"composition": "c-shortform-vertical", "props": {"title": "A", "videoSrc": "x.mp4", "showHud": True}}
    same = {**item, "props": {"title": "A", "videoSrc": "outro/y.mp4"}}
    assert prod.render_data(item) == prod.render_data(same)
    assert prod.render_data(item) != prod.render_data({**item, "props": {"title": "B"}})
    code = Path(prod.__file__).read_text(encoding="utf-8")
    key_block = code[code.index("key = digest({\"snapshot\""):][:400]
    assert "__file__" not in key_block and "finishing" not in key_block and "RENDER_VERSION" in key_block


def test_old_render_is_kept_only_when_it_was_ready_before(tmp_path):
    mp4 = tmp_path / "clip-v1-abc.mp4"
    mp4.write_bytes(b"video")
    prev = {"status": "passed", "artifact": str(mp4), "sha256": file_sha256(mp4), "key": "chave-antiga"}
    assert prod.legacy_render(prev, str(mp4)) == mp4
    assert prod.legacy_render(prev, None) is None  # não estava renderizado e aprovado antes do lote
    assert prod.legacy_render({**prev, "render_version": 1}, str(mp4)) is None  # já tem chave nova: vale a chave
    assert prod.legacy_render({**prev, "status": "failed"}, str(mp4)) is None
    assert prod.legacy_render(prev, str(tmp_path / "outro.mp4")) is None
    mp4.write_bytes(b"trocado")
    assert prod.legacy_render(prev, str(mp4)) is None


# ---------------------------------------------------------------- 2. trava

def dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def test_lock_left_by_a_dead_process_is_removed(tmp_path, capsys):
    lock = tmp_path / "public" / ".clipforge-production.lock"
    lock.parent.mkdir()
    lock.write_text(json.dumps({"pid": dead_pid(), "host": socket.gethostname()}), encoding="utf-8")
    with operation_lock(lock):
        assert json.loads(lock.read_text(encoding="utf-8"))["pid"] == os.getpid()
    assert not lock.exists() and "não existe mais" in capsys.readouterr().err
    lock.write_text(json.dumps({"pid": dead_pid()}), encoding="utf-8")  # formato antigo, só com o pid
    with operation_lock(lock):
        pass


def test_live_or_foreign_lock_still_blocks(tmp_path):
    lock = tmp_path / "x.lock"
    for info in ({"pid": os.getpid(), "host": socket.gethostname()}, {"pid": dead_pid(), "host": "outro-pc"}):
        lock.write_text(json.dumps(info), encoding="utf-8")
        with pytest.raises(ValueError, match="bloqueada"):
            with operation_lock(lock):
                pass
    lock.write_text("", encoding="utf-8")  # acabou de ser criada por alguém: espera
    assert stale_lock(lock) is None
    assert pid_alive(os.getpid()) and not pid_alive(dead_pid()) and not pid_alive("x")


# ---------------------------------------------------------------- 3. novas tentativas

def test_browser_timeout_is_retried_with_safer_flags(tmp_path, monkeypatch):
    monkeypatch.setattr(prod.time, "sleep", lambda s: None)
    log = tmp_path / "r.log"
    tail = "TimeoutError: Timed out after 25000 ms while trying to connect to the browser! Chrome logged"
    msg = prod.friendly_failure(tail)
    assert "Chromium" in msg and prod.is_transient_failure(ValueError(msg))
    seen = []

    def run(attempt):
        seen.append(attempt)
        if attempt < 2:
            raise ValueError(msg)
        return "ok"

    assert prod.with_retries(run, log) == "ok" and seen == [0, 1, 2]
    assert log.read_text(encoding="utf-8").count("[retry]") == 2
    with pytest.raises(ValueError, match="sem fonte"):
        prod.with_retries(lambda a: (_ for _ in ()).throw(ValueError("sem fonte")), log)


def test_remotion_temp_folder_is_per_job(tmp_path):
    before = os.environ.get("TEMP")
    with prod.job_temp(tmp_path / "job") as folder:
        assert folder.is_dir() and os.environ["TMPDIR"] == str(folder) and "_trabalho" in folder.parts
    assert os.environ.get("TEMP") == before


# ---------------------------------------------------------------- 4. aprovação

def approved(job):
    plan = read_json(ce._plan_path(job))
    clip = plan["clips"][0]
    clip.update(human_decision="approved", human_approval_version=clip["version"], render_status="passed",
                render_path="x.mp4")
    write_json(ce._plan_path(job), plan)


@pytest.mark.parametrize("change,kept", [
    ({"presentation": {"zoom": {"mode": "off"}}}, True),
    ({"presentation": {"framingLocks": [{"from": 0, "side": "left"}]}}, True),
    ({"presentation": {"coverFrame": 30, "textStyle": {"captions": {"uppercase": True}}}}, True),
    ({"presentation": {"emphasisWords": []}}, False),
    ({"presentation": {"openingHook": {"model": "minimal", "lines": ["OUTRO"]}}}, False),
    ({"presentation": {"zoom": {"mode": "off"}}, "fields": {"title": "Outro"}}, False),
    ({}, False),  # correção de palavra da legenda: save_clip sem nada
])
def test_technical_adjustment_keeps_approval(tmp_path, change, kept):
    from clipforge.gatekeeper import calculate_approval_snapshot
    job = _job(tmp_path)
    approved(job)
    res = ce.save_clip(job, CID, **change)
    clip = _clip(job)
    assert (clip["human_decision"] == "approved") is kept and res.get("approval_kept", False) is kept
    assert clip["render_status"] == "not_started" and "render_path" not in clip  # o vídeo precisa sair de novo
    if kept:
        plan = read_json(ce._plan_path(job))
        assert clip["approval_snapshot_sha256"] == calculate_approval_snapshot(plan, clip)


def test_technical_adjustment_on_pending_clip_stays_pending(tmp_path):
    job = _job(tmp_path)
    ce.save_clip(job, CID, presentation={"zoom": {"mode": "off"}})
    assert _clip(job)["human_decision"] != "approved"


# ---------------------------------------------------------------- 5. capa

@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg ausente")
def test_missing_cover_is_made_from_the_video(tmp_path):
    from clipforge.delivery import make_cover
    video = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=108x192:d=2", str(video)],
                   check=True)
    assert make_cover(video, tmp_path / "c.png", 30) and (tmp_path / "c.png").stat().st_size > 0
    assert not make_cover(tmp_path / "nao-existe.mp4", tmp_path / "d.png", 30)
    assert not (tmp_path / "d.part.png").exists()


def test_delivery_without_cover_warns_instead_of_failing(tmp_path, monkeypatch):
    from clipforge import delivery
    job = _job(tmp_path)
    render = tmp_path / "r" / "clip-01-v1.mp4"
    render.parent.mkdir()
    render.write_bytes(b"mp4")
    plan = read_json(ce._plan_path(job))
    clip = plan["clips"][0]
    clip.update(human_decision="approved", render_status="passed", render_path=str(render))
    clip.setdefault("presentation", {})["coverFrame"] = 10
    write_json(ce._plan_path(job), plan)
    monkeypatch.setattr(delivery, "make_cover", lambda *a, **k: False)
    monkeypatch.setattr(delivery, "export_publication", lambda items, out, names: out / "t.txt")
    res = delivery.organize_delivery(ce._plan_path(job), tmp_path / "entrega")
    assert res["count"] == 1 and "sem capa" in res["warnings"][0]


# ---------------------------------------------------------------- 6. painel

def test_panel_link_is_ipv4_and_next_brings_it_back(tmp_path, monkeypatch):
    from clipforge import cli, next as nxt
    calls = []
    monkeypatch.setattr(cli, "panel", lambda args: calls.append(args) or print(json.dumps(
        {"ok": True, "url": "http://127.0.0.1:8765/"})) or 0)
    assert cli.ensure_panel(tmp_path) == {"ok": True, "url": "http://127.0.0.1:8765/"}
    assert "http://localhost" not in Path(cli.__file__).read_text(encoding="utf-8")
    assert calls and calls[0][:2] == ["--job-dir", str(tmp_path)]
    code = Path(nxt.__file__).read_text(encoding="utf-8")
    assert '"approve", "produce", "adjust"' in code and "ensure_panel(job)" in code
