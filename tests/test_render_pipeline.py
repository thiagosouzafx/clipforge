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
    assert hardware.remotion_flags() == ["--concurrency=5", "--offthreadvideo-cache-size-in-bytes=2000000000", "--gl=angle"]
    safer = hardware.remotion_flags(safer=1)
    assert "--concurrency=4" in safer and "--timeout=90000" in safer


def test_transient_remotion_failure_is_readable_and_retried():
    from clipforge.production import friendly_failure, is_transient_failure
    esc = chr(27)
    tail = (f"Rendered 234/906\n{esc}[90mCould not extract frame from compositor Error: Request closed{esc}[39m\n"
            "An error occurred while rendering frame 234:\n Error  A delayRender() was called but not cleared after 28000ms")
    msg = friendly_failure(tail)
    assert "quadro 234" in msg and esc not in msg
    assert is_transient_failure(ValueError(msg))
    assert not is_transient_failure(ValueError("Fonte ou composição mudou durante a execução."))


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


def test_archive_delivery_keeps_folder_open_in_explorer(tmp_path):
    from clipforge.production import archive_delivery
    dest = tmp_path / "entrega"
    dest.mkdir()
    (dest / "01 - Corte.mp4").write_bytes(b"v1")
    (dest / "textos-para-postagem.txt").write_text("x", encoding="utf-8")
    old = tmp_path / "_trabalho" / "entregas-antigas" / "entrega-1"
    archive_delivery(dest, old)
    assert dest.is_dir() and not any(dest.iterdir())  # a pasta fica (o Explorer pode estar nela)
    assert (old / "01 - Corte.mp4").read_bytes() == b"v1" and (old / "textos-para-postagem.txt").is_file()
    archive_delivery(dest, tmp_path / "nada")  # entrega vazia: não cria arquivo antigo
    assert not (tmp_path / "nada").exists()
