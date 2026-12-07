"""Reabrir corte renderizado e exportar/importar os ajustes do painel (copiar e colar)."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from clipforge import clip_editor as ce
from clipforge import settings_transfer as st
from clipforge.jobpaths import VERSIONS_DIR, delivery
from clipforge.production import archive_delivery
from clipforge.runtime import read_json, write_json
from tests import test_review_and_contact_sheets as panel_tests

CID = "clip-01"


def _job(root: Path) -> Path:
    job = panel_tests.TestReviewPanelB2._build_fixture_job(None, root)  # type: ignore[arg-type]
    plan = read_json(ce._plan_path(job))
    plan["source"]["sha256"] = "a" * 64
    write_json(ce._plan_path(job), plan)
    clip = plan["clips"][0]
    # Corte "vestido" (como depois do dress): edl próprio e meta da versão atual.
    write_json(ce.preview_dir(job, CID) / "edl.json", {"fps": 30, "ranges": ce._resolve_clip_ranges(clip)})
    ce.save_meta(job, CID, {"dressed_version": int(clip.get("version", 1))})
    return job


def _clip(job: Path) -> dict:
    return ce._clip(read_json(ce._plan_path(job)), CID)


class TestReopen(unittest.TestCase):
    def test_reopen_keeps_previous_render_and_unlocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = _job(Path(tmp))
            render = job / "_trabalho" / "renders-tecnico" / "clip-01-v1-abc.mp4"
            render.parent.mkdir(parents=True, exist_ok=True)
            render.write_bytes(b"mp4")
            render.with_suffix(".png").write_bytes(b"png")
            plan = read_json(ce._plan_path(job))
            plan["clips"][0].update(render_status="passed", render_path=str(render))
            write_json(ce._plan_path(job), plan)
            self.assertEqual(len(ce.reopen_clip(job, CID)["kept"]), 2)
            with self.assertRaises(ValueError):
                ce.reopen_clip(job, CID)  # já está aberto
            self.assertEqual(_clip(job)["render_status"], "not_started")
            kept = sorted(p.name for p in (delivery(job) / VERSIONS_DIR).iterdir())
            self.assertEqual(len(kept), 2)
            self.assertTrue(all(" - versão 1." in k for k in kept))
            # A entrega nova arquiva o resto, mas não as versões guardadas.
            (delivery(job) / "01 - x.mp4").write_bytes(b"old")
            archive_delivery(delivery(job), job / "_trabalho" / "entregas-antigas" / "e1")
            self.assertTrue((delivery(job) / VERSIONS_DIR).is_dir())
            self.assertFalse((delivery(job) / "01 - x.mp4").exists())


class TestSettingsTransfer(unittest.TestCase):
    def test_code_roundtrip_restores_clip_edits_and_undo_reverts(self):
        with tempfile.TemporaryDirectory() as tmp:
            presets = Path(tmp) / "presets"
            shutil.copytree(ce.PRESETS_DIR, presets)
            with mock.patch.object(ce, "PRESETS_DIR", presets):
                job = _job(Path(tmp) / "a")
                ce.set_text_style(job, CID, {"hook": {"scale": 1.4}, "captions": {"y": 61}})
                ce.save_project_default(job, CID)
                out = st.export_settings(job)
                self.assertTrue(out["code"].startswith(st.PREFIX))
                self.assertEqual(out["summary"]["clips"], 1)
                edited = _clip(job)["presentation"]["textStyle"]
                # "Outro computador": muda o visual e importa o código.
                ce.set_text_style(job, CID, {"hook": {"scale": None}, "captions": {"y": None}})
                info = st.inspect_settings(job, out["code"])
                self.assertTrue(info["same_source"])
                self.assertEqual(info["change"], 1)
                res = st.import_settings(job, out["code"])
                self.assertEqual(res["clips"], [CID])
                self.assertEqual(_clip(job)["presentation"]["textStyle"], edited)
                self.assertEqual(st.inspect_settings(job, out["code"])["change"], 0)
                ce.history_step(job, CID)
                self.assertNotEqual(_clip(job)["presentation"]["textStyle"], edited)

    def test_other_video_takes_only_the_visual(self):
        with tempfile.TemporaryDirectory() as tmp:
            presets = Path(tmp) / "presets"
            shutil.copytree(ce.PRESETS_DIR, presets)
            with mock.patch.object(ce, "PRESETS_DIR", presets):
                job = _job(Path(tmp) / "a")
                ce.set_text_style(job, CID, {"captions": {"y": 61}})
                ce.save_project_default(job, CID)
                code = st.export_settings(job)["code"]
                ce.set_text_style(job, CID, {"captions": {"y": None}})
                plan = read_json(ce._plan_path(job))
                plan["source"]["sha256"] = "b" * 64
                write_json(ce._plan_path(job), plan)
                info = st.inspect_settings(job, code)
                self.assertFalse(info["same_source"])
                res = st.import_settings(job, code, visual_all=True)
                self.assertEqual((res["clips"], res["visual_all"]), ([], [CID]))
                self.assertEqual(_clip(job)["presentation"]["textStyle"]["captions"]["y"], 61)

    def test_bad_code_is_refused_with_a_clear_message(self):
        with self.assertRaisesRegex(ValueError, "CLIPFORGE1"):
            st.decode("oi")
        with self.assertRaisesRegex(ValueError, "incompleto"):
            st.decode(st.PREFIX + "abc")


if __name__ == "__main__":
    unittest.main()
