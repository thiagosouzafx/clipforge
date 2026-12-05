import json
from pathlib import Path

from clipforge import hardware
from clipforge.production import RenderProgress


def test_encoder_args_fallback_is_libx264():
    args = hardware.encoder_args("libx264", "master")
    assert args[:2] == ["-c:v", "libx264"] and "yuv420p" in args
    assert hardware.encoder_args("desconhecido")[:2] == ["-c:v", "libx264"]
    assert hardware.encoder_args("h264_nvenc")[:2] == ["-c:v", "h264_nvenc"]


def test_remotion_flags_respect_profile(monkeypatch):
    monkeypatch.setattr(hardware, "profile", lambda ws=None: {
        "remotion_concurrency": 5, "remotion_gl": "angle", "remotion_hw": None,
        "overrides": {"concurrency": 5}})
    assert hardware.remotion_flags() == ["--concurrency=5", "--gl=angle"]


def test_render_progress_file(tmp_path: Path):
    prog = RenderProgress(tmp_path, ["a", "b"])
    prog.start_clip("a", 100)
    prog.frames(rendered=50)
    data = json.loads((tmp_path / "_trabalho" / "render" / "render-progress.json").read_text(encoding="utf-8"))
    assert data["clip_id"] == "a" and data["total"] == 2 and data["frames_done"] == 50
    assert 0 < data["batch_pct"] < 50
    prog.end_clip(True)
    prog.finish("entrega")
    data = json.loads((tmp_path / "_trabalho" / "render" / "render-progress.json").read_text(encoding="utf-8"))
    assert data["finished"] and data["done"] == ["a"]
