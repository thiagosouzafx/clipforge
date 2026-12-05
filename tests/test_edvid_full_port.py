"""Testes dos módulos portados do Edvid para ClipForge: URL, busca de mídia, SFX _earshot, tracking, Sem legenda, Shortform batch e Longform 16:9."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from clipforge.gatekeeper import Gatekeeper, editorial_digest
from clipforge.ingest_url import download_url_source, parse_section, parse_time
from clipforge.longform import generate_chapters_from_edl, generate_srt_from_transcript, render_longform_mp4
from clipforge.media_search import is_image_bytes, search_and_download
from clipforge.nle_session import apply_style_to_plan, build_shortform_props, prepare_nle_session
from clipforge.production import build_spec, check_item
from clipforge.review_panel import ReviewPanelService
from clipforge.runtime import read_json, write_json
from clipforge.sfx import generate_sfx_stem, list_sfx_bank, synthesize_sound
from clipforge.jobpaths import work


TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def _make_16x9_clip(path: Path, *, dur: float = 2.5, w: int = 1280, h: int = 720) -> Path:
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=30:d={dur}",
            "-f", "lavfi", "-i", f"aevalsrc=0.2*sin(2*PI*260*t):s=48000:d={dur}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(path),
        ],
        check=True,
    )
    return path


class TestEdvidFullPort(unittest.TestCase):
    def test_ingest_url_parsing_and_simulate(self) -> None:
        self.assertEqual(parse_time("12:30"), 750.0)
        self.assertEqual(parse_time("01:02:03"), 3723.0)
        self.assertEqual(parse_section("12:00-25:30"), "*720.00-1530.00")
        self.assertEqual(parse_section("44:10-"), "*2650.00-inf")

        with patch("clipforge.ingest_url.subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = "Ep 01 | Canal | 10:00 | 1920x1080 | https://youtu.be/abc\n"
            res = download_url_source("https://youtu.be/abc", ".", simulate=True)
            self.assertEqual(res["status"], "simulated")
            self.assertIn("1920x1080", res["summary"])

    def test_media_search_wikimedia_and_review_panel_route(self) -> None:
        class _FakeResp:
            def __init__(self, status=200, json_data=None, content=b""):
                self.status_code = status
                self._json = json_data or {}
                self.content = content

            def raise_for_status(self) -> None:
                if self.status_code >= 400:
                    raise RuntimeError(f"HTTP {self.status_code}")

            def json(self) -> dict:
                return self._json

        def fake_get(url, params=None, headers=None, timeout=30):
            if "commons.wikimedia.org" in url:
                return _FakeResp(json_data={
                    "query": {
                        "pages": {
                            "1": {"imageinfo": [{"mime": "image/jpeg", "url": "https://img.local/html_trap", "descriptionurl": "https://commons/1", "extmetadata": {"Artist": {"value": "Alice"}, "LicenseShortName": {"value": "CC-BY"}}}]},
                            "2": {"imageinfo": [{"mime": "image/png", "thumburl": "https://img.local/valid.png", "descriptionurl": "https://commons/2", "extmetadata": {"Artist": {"value": "Bob"}, "LicenseShortName": {"value": "CC0"}}}]},
                        }
                    }
                })
            if url.endswith("html_trap"):
                return _FakeResp(content=b"<html>not an image</html>")
            return _FakeResp(content=TINY_PNG)

        self.assertFalse(is_image_bytes(b"<html>error</html>"))
        self.assertTrue(is_image_bytes(TINY_PNG))

        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp) / "job"
            job.mkdir(parents=True)
            write_json(job / "edit-plan.json", {
                "schema_version": "2.2",
                "project_id": "search-test",
                "source": {"path": "src.mp4", "duration_seconds": 5.0},
                "duration_policy": {"mode": "natural", "min_seconds": 1, "max_seconds": 30, "preferred_seconds": 5},
                "clips": [{"id": "c1", "version": 1, "title": "C1", "hook": "H", "central_idea": "I", "development": "D", "ending": "E", "editorial_reason": "R", "evidence": [], "source_start_seconds": 0.0, "source_end_seconds": 4.0, "duration_seconds": 4.0, "curation_status": "passed", "human_decision": "pending", "render_status": "not_started", "reviews": []}],
            })
            with patch("clipforge.media_search.requests.get", side_effect=fake_get):
                items = search_and_download("urna eletronica", job / "assets", source="wikimedia", count=2)
                self.assertEqual(len(items), 1)
                self.assertTrue(Path(items[0]["path"]).is_file())

                svc = ReviewPanelService(job)
                out = svc.search_media({"clip_id": "c1", "query": "urna eletronica", "source": "wikimedia"})
                self.assertTrue(out["ok"])
                self.assertEqual(len(out["items"]), 1)
                self.assertTrue(out["items"][0]["preview_url"].startswith("/media/assets/c1/search/"))

    def test_earshot_bank_252_sounds_and_sfx_stem(self) -> None:
        bank_items = list_sfx_bank()
        self.assertEqual(len(bank_items), 252)

        mono, att = synthesize_sound("whoosh_fast/tight", seed=2)
        self.assertGreater(len(mono), 1000)
        self.assertGreaterEqual(att, 0)
        self.assertLess(att, len(mono))

        mono_role, _ = synthesize_sound("click.confirm", seed=1)
        self.assertGreater(len(mono_role), 500)

        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp) / "sfxjob"
            job.mkdir(parents=True)
            src = _make_16x9_clip(job / "src.mp4", dur=3.0, w=640, h=360)
            plan = {
                "schema_version": "2.2",
                "project_id": "sfx-earshot",
                "source": {"path": str(src), "duration_seconds": 3.0},
                "duration_policy": {"mode": "natural", "min_seconds": 1, "max_seconds": 30, "preferred_seconds": 3},
                "clips": [{
                    "id": "clip-01", "version": 1, "title": "SFX", "hook": "H", "central_idea": "I",
                    "development": "D", "ending": "E", "editorial_reason": "R", "evidence": [],
                    "source_start_seconds": 0.0, "source_end_seconds": 3.0, "duration_seconds": 3.0,
                    "curation_status": "passed", "human_decision": "pending", "render_status": "not_started",
                    "reviews": [],
                    "presentation": {
                        "sfxEnabled": True,
                        "sfxEvents": [{"frame": 25, "role": "whoosh", "soundId": "whoosh_fast/tight", "label": "card 1"}],
                    },
                }],
            }
            plan["clips"][0]["human_editorial_approval"] = {
                "version": 1,
                "editorial_sha256": editorial_digest(plan, plan["clips"][0]),
                "notes": "ok",
            }
            Gatekeeper().validator.validate(plan)
            write_json(job / "edit-plan.json", plan)
            rep = generate_sfx_stem(job, "clip-01")
            self.assertTrue(rep["enabled"])
            self.assertTrue(Path(rep["stem_path"]).is_file())
            self.assertEqual(len(rep["events"]), 1)

    def test_no_captions_tracking_soundtrack_and_shortform_spec(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            job = root / "job"
            (ws / "public" / "fonts").mkdir(parents=True)
            (ws / "public" / "fonts" / "Widescreen-Ex-SemiBold.ttf").write_bytes(b"font")
            job.mkdir(parents=True)
            src = _make_16x9_clip(job / "src.mp4", dur=2.5, w=640, h=360)
            plan = {
                "schema_version": "2.2",
                "project_id": "sf-spec",
                "source": {"path": str(src), "duration_seconds": 2.5},
                "duration_policy": {"mode": "natural", "min_seconds": 1, "max_seconds": 30, "preferred_seconds": 3},
                "clips": [{
                    "id": "clip-01", "version": 1, "editorial_version": 1,
                    "title": "Sem Legenda e Trilha", "hook": "H", "central_idea": "I",
                    "development": "D", "ending": "E", "editorial_reason": "R", "evidence": [],
                    "source_start_seconds": 0.0, "source_end_seconds": 2.2, "duration_seconds": 2.2,
                    "curation_status": "passed", "human_decision": "pending", "render_status": "not_started",
                    "reviews": [],
                    "presentation": {
                        "openingHook": {"model": "podcast", "lines": ["TESTE"]},
                        "staticCameraX": 320.0,
                        "captionPreset": "stacked",
                    },
                }],
            }
            plan["clips"][0]["human_editorial_approval"] = {
                "version": 1,
                "editorial_sha256": editorial_digest(plan, plan["clips"][0]),
                "notes": "ok",
            }
            write_json(job / "edit-plan.json", plan)
            prepare_nle_session(job, "clip-01", snap=False, preview=True)

            st = apply_style_to_plan(job, "clip-01", {
                "edit": "limpa",
                "headline": "outline",
                "captions": "none",
                "accent": "#ff7713",
                "elements": {"tracking": True, "zoomAuto": True, "zoomCuts": True, "flashCut": False, "musicAI": False},
            })
            self.assertTrue((work(job, "preview") / "clip-01" / "track.json").is_file())
            ed_file = work(job, "preview") / "clip-01" / "edit-data.json"
            ed = json.loads(ed_file.read_text(encoding="utf-8"))
            self.assertEqual(ed["captionStyle"], "none")
            self.assertFalse(ed["captionsEnabled"])
            self.assertEqual(st["style"]["captions"], "none")

            # Testa preservação + staging de trilha sonora local
            track_mp3 = job / "assets" / "clip-01" / "bed.wav"
            track_mp3.parent.mkdir(parents=True, exist_ok=True)
            track_mp3.write_bytes(b"RIFF0000WAVEfmt ")
            ed["soundtrack"] = {"enabled": True, "file": "assets/clip-01/bed.wav", "volume": 0.05}
            ed_file.write_text(json.dumps(ed), encoding="utf-8")

            props = build_shortform_props(job, read_json(job / "edit-plan.json")["clips"][0], {}, public_dir=ws / "public")
            self.assertTrue((ws / "public" / props["editData"]["soundtrack"]["file"]).is_file())
            self.assertTrue(len(props["track"]) >= 2)

            spec_path = job / "spec.json"
            spec_res = build_spec(job / "edit-plan.json", None, spec_path, shortform=True)
            self.assertEqual(spec_res["count"], 1)
            spec = read_json(spec_path)
            self.assertEqual(spec["items"][0]["composition"], "clip-01-shortform-vertical")
            check_item(read_json(job / "edit-plan.json")["clips"][0], spec["items"][0])

    def test_longform_chapters_srt_and_remotion_render(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            src = _make_16x9_clip(d / "src.mp4", dur=2.5, w=1280, h=720)
            edl = d / "edl.json"
            write_json(edl, {
                "fps": 30,
                "sources": {"main": str(src)},
                "grade": "none",
                "ranges": [
                    {"source": "main", "start": 0.0, "end": 0.8, "chapter": "Intro"},
                    {"source": "main", "start": 0.9, "end": 1.6, "chapter": "Meio"},
                    {"source": "main", "start": 1.7, "end": 2.4, "chapter": "Fim"},
                ],
            })
            ch = generate_chapters_from_edl(edl, d / "chapters.txt")
            self.assertEqual(ch["count"], 3)
            self.assertTrue(ch["text"].startswith("0:00 Intro"))

            tr = d / "transcript.json"
            write_json(tr, {
                "segments": [{
                    "id": 0, "start": 0.1, "end": 1.8, "source_start": 0.1, "source_end": 1.8,
                    "text": "Primeiro bloco do vídeo longo.",
                    "words": [
                        {"word": "Primeiro", "start": 0.1, "end": 0.4},
                        {"word": "bloco", "start": 0.45, "end": 0.8},
                        {"word": "do", "start": 0.85, "end": 1.0},
                        {"word": "vídeo", "start": 1.05, "end": 1.35},
                        {"word": "longo.", "start": 1.4, "end": 1.8},
                    ],
                }]
            })
            srt = generate_srt_from_transcript(transcript_path=tr, out_path=d / "captions.srt")
            self.assertGreaterEqual(srt["cues"], 1)
            self.assertIn("00:00:00,100 -->", (d / "captions.srt").read_text(encoding="utf-8"))

            if os.environ.get("CLIPFORGE_MEDIA_TEST") == "1":
                ws = Path(r"E:\clipforge-v2")
                job = d / "lf_job"
                job.mkdir()
                shutil.copy2(tr, job / "transcript.json")
                out_mp4 = job / "renders" / "longform_final.mp4"
                try:
                    ren = render_longform_mp4(
                        job,
                        edl,
                        out_mp4,
                        edit_data={
                            "accent": "#ff7713",
                            "lowerThirds": [{"name": "Teste", "title": "Canal", "start": 0.2, "dur": 1.2}],
                            "callouts": [{"text": "2x", "start": 0.5, "dur": 1.0}],
                        },
                        workspace=ws,
                    )
                    self.assertTrue(ren["ok"])
                    self.assertTrue(out_mp4.is_file())
                    self.assertTrue((job / "longform" / "chapters.txt").is_file())
                    self.assertTrue((job / "longform" / "captions.srt").is_file())
                finally:
                    shutil.rmtree(ws / "public" / "longform" / job.name, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
