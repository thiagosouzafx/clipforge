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

    def test_export_only_checked_parts_and_import_only_chosen(self):
        with tempfile.TemporaryDirectory() as tmp:
            presets = Path(tmp) / "presets"
            shutil.copytree(ce.PRESETS_DIR, presets)
            with mock.patch.object(ce, "PRESETS_DIR", presets):
                job = _job(Path(tmp) / "a")
                ce.set_text_style(job, CID, {"captions": {"y": 61}, "hook": {"hideCaptions": True}})
                ce.set_transitions(job, CID, {"effect": "glitch", "sound": "zip"})
                (s, e), = [(r["start"], r["end"]) for r in ce.load_edl(job, _clip(job))["ranges"]]
                t = ce._frame(s + (e - s) / 2)
                ce.set_split(job, CID, t)
                full = st.export_settings(job)
                self.assertEqual([x["id"] for x in full["catalog"]["sections"]], ["visual", "clips", "fonts"])
                self.assertEqual(full["available"]["c_transitions"], 1)
                self.assertEqual(full["available"]["c_edges"], 1)
                # Só as transições: o código não leva a legenda nem as bordas.
                only_tr = st.export_settings(job, ["c_transitions"])
                data = st.decode(only_tr["code"])
                pres = data["clips"][CID]["fields"]["presentation"]
                self.assertEqual(set(pres), {"transitions"})
                self.assertNotIn("edl", data["clips"][CID])
                info = st.inspect_settings(job, only_tr["code"])
                self.assertEqual([p for p, n in info["available"].items() if n], ["c_transitions"])
                # Destino: legenda, divisão e transição mudam; importar só a transição deixa o resto.
                ce.set_text_style(job, CID, {"captions": {"y": None}, "hook": {"hideCaptions": None}})
                ce.set_transitions(job, CID, {"effect": "off"})
                ce.set_split(job, CID, t, remove=True)
                code = full["code"]
                info = st.inspect_settings(job, code, ["c_transitions"])
                self.assertEqual(info["clips"][0]["parts"], ["c_transitions"])
                res = st.import_settings(job, code, parts=["c_transitions"])
                self.assertEqual(res["clips"], [CID])
                clip = _clip(job)
                self.assertEqual(clip["presentation"]["transitions"]["effect"], "glitch")
                self.assertNotIn("y", (clip["presentation"].get("textStyle") or {}).get("captions") or {})
                self.assertNotIn("splits", clip["presentation"])
                # Depois o resto: legenda (com ocultar durante o hook) e a divisão voltam.
                st.import_settings(job, code, parts=["c_hook", "c_captions", "c_edges"])
                clip = _clip(job)
                self.assertEqual(clip["presentation"]["textStyle"]["captions"]["y"], 61)
                self.assertTrue(clip["presentation"]["textStyle"]["hook"]["hideCaptions"])
                self.assertEqual(clip["presentation"]["splits"], [t])
                self.assertEqual(len(ce.load_edl(job, clip)["ranges"]), 2)
                # only=[] não importa corte nenhum.
                ce.set_transitions(job, CID, {"effect": "off"})
                self.assertEqual(st.import_settings(job, code, parts=["c_transitions"], only=[])["clips"], [])

    def test_visual_parts_merge_into_project_default_and_transitions_rule(self):
        with tempfile.TemporaryDirectory() as tmp:
            presets = Path(tmp) / "presets"
            shutil.copytree(ce.PRESETS_DIR, presets)
            with mock.patch.object(ce, "PRESETS_DIR", presets):
                job = _job(Path(tmp) / "a")
                ce.set_text_style(job, CID, {"captions": {"y": 61}})
                ce.set_transitions(job, CID, {"effect": "whip"})
                ce.save_project_default(job, CID)
                _, panel = st._preset_panel(job)
                self.assertEqual(panel["transitions"]["effect"], "whip")
                self.assertEqual(ce.load_preset(job)["transitions"]["effect"], "whip")
                code = st.export_settings(job, ["v_transitions", "v_captions"])["code"]
                # Outro projeto: só a legenda é aplicada; a regra de transição do destino fica.
                ce.set_text_style(job, CID, {"captions": {"y": 20}})
                ce.set_transitions(job, CID, {"effect": "fade"})
                ce.save_project_default(job, CID)
                res = st.import_settings(job, code, parts=["v_captions"])
                self.assertTrue(Path(res["preset"]).is_file())
                _, panel = st._preset_panel(job)
                self.assertEqual(panel["text"]["captions"]["y"], 61)
                self.assertEqual(panel["transitions"]["effect"], "fade")
                self.assertTrue(list((job / "_trabalho" / "importacoes").glob("*.yaml")))  # preset anterior guardado

    def test_old_v1_code_still_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            presets = Path(tmp) / "presets"
            shutil.copytree(ce.PRESETS_DIR, presets)
            with mock.patch.object(ce, "PRESETS_DIR", presets):
                job = _job(Path(tmp) / "a")
                ce.set_text_style(job, CID, {"captions": {"y": 61}})
                clip = _clip(job)
                v1 = {"app": "clipforge", "v": 1, "job": job.name, "source_sha256": "a" * 64,
                      "preset": {"name": "ivp-culto", "panel": None}, "fonts": {},
                      "clips": {CID: {"fields": st._local_state(job, clip)[0], "edl": None, "meta": {}}}}
                code = st.encode(v1)
                ce.set_text_style(job, CID, {"captions": {"y": None}})
                info = st.inspect_settings(job, code)
                self.assertEqual(info["version"], 1)
                self.assertEqual(info["change"], 1)
                self.assertTrue(info["available"]["c_captions"])
                st.import_settings(job, code)
                self.assertEqual(_clip(job)["presentation"]["textStyle"]["captions"]["y"], 61)

    def test_catalog_covers_every_presentation_key(self):
        import json
        schema = json.loads((Path(ce.__file__).parent / "schemas" / "edit-plan.schema.json").read_text(encoding="utf-8"))
        keys = set(schema["$defs"]["clip"]["properties"]["presentation"]["properties"])
        self.assertEqual(keys - st._KNOWN_PRES, set(), "chave nova da presentation sem item no exportar/importar")

    def test_bad_code_is_refused_with_a_clear_message(self):
        with self.assertRaisesRegex(ValueError, "CLIPFORGE1"):
            st.decode("oi")
        with self.assertRaisesRegex(ValueError, "incompleto"):
            st.decode(st.PREFIX + "abc")


if __name__ == "__main__":
    unittest.main()
