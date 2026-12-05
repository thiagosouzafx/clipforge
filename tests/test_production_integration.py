"""Opt-in real FFmpeg/Remotion smoke test using synthetic media only."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from clipforge.gatekeeper import calculate_approval_snapshot
from clipforge.production import run_batch
from clipforge.runtime import read_json, write_json
from tests.test_gatekeeper import make_test_plan


@unittest.skipUnless(os.environ.get("CLIPFORGE_MEDIA_TEST") == "1", "Set CLIPFORGE_MEDIA_TEST=1 to render synthetic media.")
class SyntheticProductionTest(unittest.TestCase):
    def test_real_render_and_resume(self):
        self.render_example("ClipReviewComposition")

    def test_real_adaptive_render_and_resume(self):
        self.render_example("PodcastAdaptiveComposition")

    def render_example(self, component):
        repository = Path(__file__).resolve().parent.parent
        # Nested under the repository so Node can find the installed dependencies.
        with tempfile.TemporaryDirectory(dir=repository / "scratch") as directory:
            workspace = Path(directory)
            remotion = workspace / "remotion"
            for folder in (remotion, remotion / "framing", remotion / "styles", remotion / "subtitles", remotion / "tracking", workspace / "public/fonts"):
                folder.mkdir(parents=True, exist_ok=True)
            for name in ("PodcastAdaptiveComposition.tsx", "ClipReviewComposition.tsx", "OpeningHook.tsx", "EditTreatment.tsx", "SubtitlesOverlay.tsx", "HudOverlay.tsx", "utils.ts", "types.ts", "styles/captionPreset.ts"):
                shutil.copy2(repository / "remotion" / name, remotion / name)
            shutil.copytree(repository / "remotion" / "captions", remotion / "captions", dirs_exist_ok=True)
            for name in ("package.json", "package-lock.json", "tsconfig.json"):
                shutil.copy2(repository / name, workspace / name)
            shutil.copytree(repository / "public/fonts", workspace / "public/fonts", dirs_exist_ok=True)
            (workspace / "remotion.config.ts").write_text('import {Config} from "@remotion/cli/config"; Config.setPublicDir("./public");', encoding="utf-8")
            (remotion / "tracking/index.ts").write_text('export const allTrackingData: Record<string, any> = {}; export const getInterpolatedCameraX = () => 960;', encoding="utf-8")
            (remotion / "subtitles/index.ts").write_text('export const allSubtitlesMap: Record<string, any[]> = {"clip-001":[{id:0,start:0.3,end:1.3,text:"TESTE",words:[{word:"TESTE",start:0.3,end:1.3}]}]};', encoding="utf-8")
            (remotion / "framing/ivpcast_segments.ts").write_text("export const ivpcastSegmentsMap = {};")
            source = workspace / "source.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30",
                            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "2", "-c:v", "libx264",
                            "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)], check=True)
            plan = make_test_plan(start_seconds=0.3, end_seconds=1.3, duration_seconds=1, source_duration=2,
                                  source_path=str(source), human_decision="pending", render_status="not_started", human_approval_version=None)
            plan["source"]["sha256"] = None
            props = {"clipId": "clip-001", "version": 1, "title": "Synthetic test", "theme": "test", "adjudicatedVerdict": "passa",
                     "videoSrc": "unused.mp4", "proxyHeadroomStart": 0, "proxyHeadroomEnd": 2, "inPointSeconds": 0.3,
                     "outPointSeconds": 1.3, "showSubtitles": True, "subtitleFontSize": 26, "showHud": True,
                     "aspectRatio": "9:16", "humanDecision": "pending", "originalNominalStart": 0.3,
                     "originalNominalEnd": 1.3, "containSource": False, "scenes": [], "staticCameraX": 960}
            hook = {"model":"minimal","lines":["UMA ESCOLHA","MUDA TUDO"]}
            presentation = {"openingHook":hook, "coverFrame":12, "editStyle":{"style":"virada",
                            "cues":[{"startFrame":3,"endFrame":19,"cutawayFrame":8,"text":"Mudou aqui"}]}}
            if component == "PodcastAdaptiveComposition":
                props["segments"] = [
                    {"startFrame":0,"endFrame":15,"sourceShotType":"wide_two_shot","activeSpeaker":"host","topCameraX":355},
                    {"startFrame":15,"endFrame":30,"sourceShotType":"guest_closeup","cameraX":955},
                ]
            props.update(presentation)
            plan["clips"][0]["presentation"] = presentation
            from clipforge.publication import CTA
            plan["clips"][0]["social_copy"] = [" ".join(["teste"]*25), " ".join(["teste"]*16+[CTA])]
            root = '''import React from "react"; import {Composition, registerRoot} from "remotion";
import {ClipReviewComposition} from "./ClipReviewComposition";
const Root = () => <Composition id="synthetic" component={ClipReviewComposition} fps={30} width={1080} height={1920}
durationInFrames={30} defaultProps={PROPS}/>; registerRoot(Root);'''.replace("ClipReviewComposition", component).replace("PROPS", json.dumps(props))
            (remotion / "index.tsx").write_text(root, encoding="utf-8")
            plan_path = workspace / "edit-plan.json"
            spec_path = workspace / "spec.json"
            write_json(plan_path, plan)
            write_json(spec_path, {"items": [{"id": "clip-001", "composition": "synthetic", "entry": "remotion/index.tsx", "props": props}]})
            run_batch(plan_path, spec_path, workspace, bind=True)
            plan = read_json(plan_path)
            clip = plan["clips"][0]
            clip.update(human_decision="approved", human_approval_version=1)
            clip["approval_snapshot_sha256"] = calculate_approval_snapshot(plan, clip)
            write_json(plan_path, plan)
            first = run_batch(plan_path, spec_path, workspace, execute=True)
            self.assertEqual(first["status"], "passed", first)
            output = Path(first["clips"][0]["artifact"])
            poster = output.with_suffix(".png")
            self.assertTrue(poster.is_file())
            import hashlib
            def pixels(path):
                data = subprocess.check_output(["ffmpeg","-v","error","-i",str(path),"-frames:v","1",
                                               "-pix_fmt","rgb24","-f","rawvideo","-"])
                self.assertEqual(len(data), 1080*1920*3)
                return hashlib.sha256(data).digest()
            self.assertEqual(pixels(poster), pixels(output))
            poster.unlink()  # A cached MP4 can repair its missing poster.
            second = run_batch(plan_path, spec_path, workspace, execute=True)
            self.assertTrue(poster.is_file())
            self.assertEqual(second["clips"][0]["status"], "cached")


if __name__ == "__main__":
    unittest.main()
