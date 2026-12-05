import copy
import json
import sys
from pathlib import Path
import tempfile
import unittest
import io
from contextlib import redirect_stdout
from unittest.mock import patch
from unittest.mock import MagicMock

from clipforge.evidence import apply_adjustments, find_phrase, packets
from clipforge.gatekeeper import Gatekeeper, MediaMetadata, calculate_approval_snapshot, editorial_digest
from clipforge.production import approve_batch, build_spec, run_batch
from clipforge.trim_review import confirm_applied
from clipforge.publication import CTA
from clipforge.runtime import read_json, write_json, operation_lock
from tests.test_gatekeeper import make_test_plan
from tests.test_ingestion import make_dummy_transcribe_mock
from clipforge.job import IngestionJobRunner, JobError
from clipforge.inspector import MediaInspection
from clipforge.audio import AudioTimelineMapping
from clipforge.transcriber import WhisperTranscriber, WhisperConfig


TRANSCRIPT = {"segments": [{"source_start": 10, "source_end": 20, "text": "Uma ideia completa.",
    "words": [{"word": "Uma", "source_start": 10, "source_end": 11},
              {"word": "ideia", "source_start": 11, "source_end": 12},
              {"word": "completa.", "source_start": 12, "source_end": 13}]}]}


class OperationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.plan_path = self.root / "edit-plan.json"
        self.transcript_path = self.root / "transcript.json"
        self.request_path = self.root / "request.json"
        self.plan = make_test_plan()
        write_json(self.plan_path, self.plan)
        write_json(self.transcript_path, TRANSCRIPT)

    def gate(self, plan):
        clip = plan["clips"][0]
        clip["approval_snapshot_sha256"] = calculate_approval_snapshot(plan, clip)
        gate = Gatekeeper(media_prober=lambda _: MediaMetadata(300, width=1920, height=1080, fps=30))
        return gate.verify_clip(plan, clip["id"])

    def test_invalid_reviews_are_blocked(self):
        mutations = [lambda r: r.update(candidate_version=999),
                     lambda r: r.update(candidate_id="clip-other"),
                     lambda r: r.update(critical_blockers=["missing_end"]),
                     lambda r: r.update(reviewer_id="rev-a")]
        for mutation in mutations:
            plan = copy.deepcopy(self.plan)
            mutation(plan["clips"][0]["reviews"][1])
            with self.subTest(mutation=mutation):
                self.assertFalse(self.gate(plan).authorized)

    def test_explicit_human_editorial_decision_is_version_and_content_bound(self):
        clip = self.plan["clips"][0]
        clip["reviews"] = []
        clip["human_editorial_approval"] = {
            "version": clip["version"],
            "editorial_sha256": editorial_digest(self.plan, clip),
            "notes": "Decisão editorial explícita do usuário.",
        }
        self.assertTrue(self.gate(self.plan).authorized)
        clip["source_end_seconds"] -= 1
        clip["duration_seconds"] -= 1
        self.assertFalse(self.gate(self.plan).authorized)

    def test_human_editorial_decision_invalidated_by_trim(self):
        clip = self.plan["clips"][0]
        clip["human_editorial_approval"] = {
            "version": clip["version"],
            "editorial_sha256": editorial_digest(self.plan, clip),
            "notes": "Decisão editorial explícita do usuário.",
        }
        write_json(self.plan_path, self.plan)
        write_json(self.request_path, [{"id": "clip-001", "expected_version": 1, "start": 11}])
        apply_adjustments(self.plan_path, self.transcript_path, self.request_path)
        self.assertNotIn("human_editorial_approval", read_json(self.plan_path)["clips"][0])

    def test_confirm_applied_trim_restores_safe_presentation_and_records_user_acceptance(self):
        clip = self.plan["clips"][0]
        clip["presentation"] = {
            "openingHook": {"model": "podcast", "lines": ["TESTE"]},
            "showSubtitles": True,
            "subtitleFontSize": 26,
            "assets_sha256": "stale", "coverFrame":55,
            "editStyle":{"style":"cadencia","cues":[{"startFrame":40,"endFrame":55,"text":"Agora"}]},
        }
        write_json(self.plan_path, self.plan)
        write_json(self.request_path, [{"id": "clip-001", "expected_version": 1, "start": 11}])
        apply_adjustments(self.plan_path, self.transcript_path, self.request_path)
        result = confirm_applied(self.root, "Aceite explícito do usuário.")
        updated = read_json(self.plan_path)
        confirmed = updated["clips"][0]
        self.assertEqual(result["status"], "confirmed")
        self.assertEqual(confirmed["curation_status"], "passed")
        self.assertNotIn("assets_sha256", confirmed["presentation"])
        self.assertEqual(confirmed["presentation"]["coverFrame"], 25)
        self.assertEqual(confirmed["presentation"]["editStyle"]["cues"][0]["startFrame"], 10)
        self.assertEqual(confirmed["presentation"]["openingHook"]["lines"], ["TESTE"])
        self.assertEqual(confirmed["human_editorial_approval"]["editorial_sha256"], editorial_digest(updated, confirmed))

    def test_compact_review_and_explicit_chain(self):
        clip = self.plan["clips"][0]
        for review in clip["reviews"]:
            review.pop("criteria")
        self.assertTrue(self.gate(self.plan).authorized)
        clip.update(version=2, human_approval_version=2)
        clip["reviews"][2]["candidate_version"] = 2
        self.assertFalse(self.gate(self.plan).authorized)
        clip["reviews"][0]["continued_by"] = {"role": "B", "candidate_version": 1}
        clip["reviews"][1]["continued_by"] = {"role": "C", "candidate_version": 2}
        self.assertTrue(self.gate(self.plan).authorized)

    def test_visual_inheritance_rejects_material_change(self):
        clip = self.plan["clips"][0]
        clip.update(version=2, human_approval_version=2, editorial_version=1)
        clip["editorial_sha256"] = editorial_digest(self.plan, clip)
        self.assertTrue(self.gate(self.plan).authorized)
        clip["source_end_seconds"] = 39
        clip["duration_seconds"] = 29
        self.assertFalse(self.gate(self.plan).authorized)

    def test_phrase_search_and_blind_packet(self):
        self.assertEqual(find_phrase(TRANSCRIPT, "ideia completa"), [{"start": 11, "end": 13}])
        duplicate = {"segments": TRANSCRIPT["segments"] * 2}
        self.assertEqual(len(find_phrase(duplicate, "ideia")), 2)
        packet = packets(self.plan, TRANSCRIPT, ["clip-001"])
        self.assertNotIn("title", packet["candidates"][0])
        self.assertNotIn("reviews", packet["candidates"][0])

    def test_atomic_adjustment_and_retry(self):
        write_json(self.request_path, [{"id": "clip-001", "expected_version": 1, "start_phrase": "ideia"}])
        result = apply_adjustments(self.plan_path, self.transcript_path, self.request_path)
        self.assertEqual(result["status"], "executed")
        clip = read_json(self.plan_path)["clips"][0]
        self.assertEqual(clip["source_start_seconds"], 11)
        self.assertEqual(clip["human_decision"], "pending")
        self.assertEqual(clip["reviews"], [])
        self.assertEqual(apply_adjustments(self.plan_path, self.transcript_path, self.request_path)["status"], "cached")

    def test_adjustment_failure_does_not_change_plan(self):
        original = self.plan_path.read_bytes()
        write_json(self.request_path, [{"id": "clip-001", "expected_version": 1, "start": 12},
                                       {"id": "clip-missing", "expected_version": 1, "end": 20}])
        with self.assertRaises(ValueError):
            apply_adjustments(self.plan_path, self.transcript_path, self.request_path)
        self.assertEqual(original, self.plan_path.read_bytes())

    def test_visual_adjustment_keeps_editorial_review(self):
        write_json(self.request_path, [{"id": "clip-001", "expected_version": 1,
                                       "presentation": {"staticCameraX": 900, "subtitleFontSize": 30}}])
        apply_adjustments(self.plan_path, self.transcript_path, self.request_path)
        updated = read_json(self.plan_path)
        clip = updated["clips"][0]
        self.assertEqual(clip["curation_status"], "passed")
        self.assertEqual(clip["editorial_version"], 1)
        clip.update(human_decision="approved", human_approval_version=2)
        self.assertTrue(self.gate(updated).authorized)

    def setup_production(self):
        (self.root / "remotion").mkdir()
        (self.root / "remotion/index.ts").write_text("// fixture")
        font = self.root / "public/fonts/Widescreen-Ex-SemiBold.ttf"
        font.parent.mkdir(parents=True)
        font.write_bytes(b"font-fixture")
        source = self.root / "source.mp4"
        source.write_bytes(b"source-fixture")
        browser_name = "chrome-headless-shell.exe" if sys.platform == "win32" else "chrome-headless-shell"
        for name in ("node_modules/@remotion/cli/remotion-cli.js", f"node_modules/.remotion/chrome-headless-shell/{browser_name}"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture")
        self.plan["source"].update(path=str(source), sha256=None)
        clip = self.plan["clips"][0]
        clip.update(human_decision="pending", render_status="not_started")
        hook = {"model": "podcast", "lines": ["O que mudou", "naquele dia?"], "accentLine": 1}
        clip["presentation"] = {"openingHook": hook}
        clip["social_copy"] = [" ".join(["texto"] * 25), " ".join(["texto"] * 16 + [CTA])]
        write_json(self.plan_path, self.plan)
        spec = {"items": [{"id": clip["id"], "composition": "clip-001-vertical", "props": {
            "clipId": clip["id"], "version": 1, "inPointSeconds": 10, "outPointSeconds": 40,
            "aspectRatio": "9:16", "showSubtitles": True, "subtitleFontSize": 26,
            "containSource": False, "scenes": [], "staticCameraX": 900, "openingHook": hook}}]}
        spec_path = self.root / "spec.json"
        write_json(spec_path, spec)
        run_batch(self.plan_path, spec_path, self.root, bind=True)
        self.assertIn("Gancho: O que mudou naquele dia?", (self.root / "_trabalho" / "render" / "textos-para-postagem-previa.txt").read_text(encoding="utf-8"))
        approval = approve_batch(self.plan_path)
        self.assertEqual(approval["status"], "approved")
        return spec_path

    def test_production_uses_original_and_resumes(self):
        spec = self.setup_production()
        calls = []
        fail_first_render = [True]

        def execute(command, workspace, log):
            calls.append(command)
            if command[0] != "ffmpeg" and fail_first_render[0]:
                fail_first_render[0] = False
                raise ValueError("simulated render interruption")
            Path(command[-1] if command[0] == "ffmpeg" else command[5]).write_bytes(b"video-fixture")

        def metadata(path):
            is_source = Path(path).name == "source.mp4"
            is_output = Path(path).parent.name in {"renders", "_tecnico", "renders-tecnico"}
            return {"streams": [{"codec_type": "video", "codec_name": "h264", "width": 1080 if is_output else 1920,
                                 "height": 1920 if is_output else 1080, "avg_frame_rate": "30/1"},
                                {"codec_type": "audio", "codec_name": "aac"}],
                    "format": {"duration": "300" if is_source else "30", "bit_rate": "6100000"}}

        with patch("clipforge.production.probe", side_effect=metadata), patch("clipforge.production.logged_run", side_effect=execute), \
             patch("clipforge.production.shutil.which", return_value="npx"), \
             patch("clipforge.gatekeeper.probe_media_file", return_value=MediaMetadata(300, fps=30)):
            result = run_batch(self.plan_path, spec, self.root, execute=True)
            self.assertEqual(result["status"], "failed")
            self.assertFalse((self.root / "entrega/textos-para-postagem.txt").exists())
            result = run_batch(self.plan_path, spec, self.root, execute=True)
            self.assertEqual(result["status"], "passed", result)
            self.assertIn(str(self.root / "source.mp4"), calls[0])
            remotion_command = next(command for command in calls if command[0] != "ffmpeg")
            self.assertIn("--public-dir", remotion_command)
            isolated = Path(remotion_command[remotion_command.index("--public-dir") + 1])
            self.assertTrue((isolated / "fonts/Widescreen-Ex-SemiBold.ttf").is_file())
            self.assertEqual(len(list((isolated / "production").rglob("*.mp4"))), 1)
            props = read_json(next((self.root / "_trabalho/renders-tecnico").glob("*-props.json")))
            self.assertTrue(props["videoSrc"].startswith("production/"))
            self.assertEqual(props["proxyHeadroomStart"], 10)
            result = run_batch(self.plan_path, spec, self.root, execute=True)
            self.assertEqual(result["clips"][0]["status"], "cached")
            self.assertEqual(len(calls), 4)
            self.assertEqual(read_json(self.plan_path)["clips"][0]["render_status"], "passed")
            self.assertIn(next(Path(result["delivery"]).glob("*.mp4")).name, Path(result["publication"]).read_text(encoding="utf-8"))

    def test_changed_spec_requires_approval_again(self):
        spec = self.setup_production()
        changed = read_json(spec)
        changed["items"][0]["props"]["staticCameraX"] = 500
        write_json(spec, changed)
        with self.assertRaisesRegex(ValueError, "Apresentação"):
            run_batch(self.plan_path, spec, self.root, execute=True)
        run_batch(self.plan_path, spec, self.root, bind=True, repair=True)
        repaired = read_json(self.plan_path)["clips"][0]
        self.assertEqual(repaired["human_decision"], "pending")
        self.assertNotIn("approval_snapshot_sha256", repaired)

    def test_build_spec_requires_current_framing_version(self):
        clip = self.plan["clips"][0]
        clip["presentation"] = {
            "openingHook": {"model": "podcast", "lines": ["TESTE"]},
            "showSubtitles": True,
            "subtitleFontSize": 26,
        }
        write_json(self.plan_path, self.plan)
        framing = self.root / "framing.json"
        write_json(framing, {"clips": [{"clip_id": clip["id"], "version": clip["version"], "segments": [{"layout": "individual_full_vertical","startFrame":0,"endFrame":900,"cameraX":942,"sourceShotType":"guest_closeup"}]}]})
        output = self.root / "spec.json"
        result = build_spec(self.plan_path, framing, output)
        self.assertEqual(result["count"], 1)
        self.assertEqual(read_json(output)["items"][0]["props"]["openingHook"]["lines"], ["TESTE"])
        self.assertEqual(read_json(output)["items"][0]["props"]["topHeightPercent"], 0.6833)
        data = read_json(framing)
        data["clips"][0]["version"] = 999
        write_json(framing, data)
        with self.assertRaisesRegex(ValueError, "outra versão"):
            build_spec(self.plan_path, framing, output)

    def test_ingestion_resume_and_changed_source(self):
        source = self.root / "input.mp4"
        source.write_bytes(b"source")
        inspector = MagicMock()
        inspector.inspect.return_value = MediaInspection(str(source), 6, None, "mp4", 30, 0)
        extractor = MagicMock()

        def extract(source_path, output_path, **kwargs):
            Path(output_path).write_bytes(b"audio")
            return output_path, AudioTimelineMapping(0, 0, 0, 16000, 1, str(output_path))

        extractor.extract.side_effect = extract
        model = make_dummy_transcribe_mock()
        transcriber = WhisperTranscriber(WhisperConfig(), model_loader=lambda _: model)
        runner = IngestionJobRunner(self.root / "jobs", inspector, extractor, transcriber)
        runner.run(source, "example")
        runner.run(source, "example", resume=True)
        self.assertEqual(model.transcribe.call_count, 1)
        self.assertEqual(extractor.extract.call_count, 1)
        source.write_bytes(b"changed-source")
        with self.assertRaises(JobError):
            runner.run(source, "example", resume=True)

    def test_ingestion_resumes_audio_after_asr_failure(self):
        source = self.root / "input.mp4"
        source.write_bytes(b"source")
        inspector = MagicMock()
        inspector.inspect.return_value = MediaInspection(str(source), 6, None, "mp4", 30, 0)
        extractor = MagicMock()

        def extract(source_path, output_path, **kwargs):
            Path(output_path).write_bytes(b"audio")
            return output_path, AudioTimelineMapping(0, 0, 0, 16000, 1, str(output_path))

        extractor.extract.side_effect = extract
        model = make_dummy_transcribe_mock()
        transcriber = WhisperTranscriber(WhisperConfig(), model_loader=lambda _: model)
        runner = IngestionJobRunner(self.root / "jobs", inspector, extractor, transcriber)
        with patch.object(transcriber, "transcribe", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                runner.run(source, "example")
        runner.run(source, "example", resume=True)
        self.assertEqual(extractor.extract.call_count, 1)

    def test_tracking_cache_uses_source_and_parameters(self):
        from clipforge.generate_all_tracking import run_batch_tracking
        source = self.root / "source.mp4"
        source.write_bytes(b"source")
        model = self.root / "model.onnx"
        model.write_bytes(b"model")
        self.plan["source"]["path"] = str(source)
        write_json(self.plan_path, self.plan)
        data = {"clip_id": "clip-001", "clip_duration": 30, "is_valid_for_review": True,
                "detection_rate": 1, "subject_contained_rate": 1,
                "min_camera_x": 900, "max_camera_x": 900, "mean_camera_x": 900,
                "pan_range_px": 0, "is_dynamic": False, "keyframes": [{"t": 0, "x": 900}]}
        with patch("clipforge.generate_all_tracking.calculate_clip_tracking", return_value=data) as calculate, \
             patch("clipforge.generate_all_tracking.export_remotion_tracking_ts"):
            run_batch_tracking(self.root, model_path=model)
            result = run_batch_tracking(self.root, model_path=model, resume=True)
            self.assertEqual(result["cache_hits"], 1)
            self.assertEqual(calculate.call_count, 1)
            run_batch_tracking(self.root, model_path=model, resume=True, sample_interval=1)
            self.assertEqual(calculate.call_count, 2)

    def test_tracking_ts_declares_sample_interval(self):
        from clipforge.tracking import export_remotion_tracking_ts
        output = self.root / "tracking.ts"
        export_remotion_tracking_ts(output, {
            "clip-001": {
                "version": 1,
                "clip_duration": 30,
                "sample_interval": 0.5,
                "keyframes": [{"t": 0, "x": 900}],
            }
        })
        source = output.read_text(encoding="utf-8")
        self.assertIn("sample_interval: number;", source)
        self.assertIn('"sample_interval": 0.5', source)

    def test_studio_status_has_compact_json(self):
        from clipforge.studio import main
        output = io.StringIO()
        with patch("sys.argv", ["studio", "status", "--job-dir", str(self.root), "--json"]), redirect_stdout(output):
            main()
        response = json.loads(output.getvalue())
        self.assertEqual(response["status"], "executed")
        self.assertTrue(Path(response["log"]).is_file())

    def test_active_lock_is_not_stolen(self):
        lock = self.root / "operation.lock"
        with operation_lock(lock):
            with self.assertRaises(ValueError):
                with operation_lock(lock):
                    self.fail("Concurrent operation was allowed")
            self.assertTrue(lock.is_file())
        self.assertFalse(lock.exists())


if __name__ == "__main__":
    unittest.main()
