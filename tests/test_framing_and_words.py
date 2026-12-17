"""Enquadramento automático, ênfase intercalada nas emendas e correção de palavra no painel."""

import tempfile
import unittest
from pathlib import Path

from clipforge import clip_editor as ce
from clipforge import framing
from clipforge.nle_session import build_shortform_edit_data
from clipforge.runtime import read_json, write_json
from tests import test_review_and_contact_sheets as panel_tests


class TestAlternateZoom(unittest.TestCase):
    def test_alternates_at_every_splice_and_skips_tiny_pieces(self):
        cuts = [0.0, 3.0, 6.0, 6.4, 9.0, 12.0]
        edl = {"ranges": [{"start": 0.0, "end": 15.0}], "total_duration_s": 15.0,
               "jcut_timeline": [{"video_start_in_output": c} for c in cuts]}
        clip = {"id": "c", "title": "t", "presentation": {
            "zoom": {"mode": "marked", "alternate": True, "intensity": 12, "effect": "fixo"},
            "zoomSegments": [{"sourceStart": 13.0, "sourceEnd": 14.0}]}}
        zc = build_shortform_edit_data(clip, edl, [], {"elements": {}, "captions": "simples"})["zoomCuts"]
        manual, auto = zc[0], [z for z in zc if z.get("auto")]
        self.assertEqual((manual["start"], manual["end"]), (13.0, 14.0))  # o Z marcado vem primeiro (prioridade)
        # 3→6 com ênfase; 6→6,4 é curto demais e segue o enquadramento anterior (não pisca); 6,4→9 normal; 9→12 ênfase.
        self.assertEqual([(z["start"], z["end"]) for z in auto], [(3.0, 6.4), (9.0, 12.0)])
        self.assertTrue(all(z["scale"] == 1.12 and z["effect"] == "fixo" for z in auto))
        clip["presentation"]["zoom"]["mode"] = "off"
        self.assertEqual(build_shortform_edit_data(clip, edl, [], {"elements": {}})["zoomCuts"], [])

    def test_alternate_zoom_follows_the_picture_cut_on_j_cut(self):
        # Emenda J de 300 ms: o áudio emenda em 4,0 s e 9,0 s, a imagem troca em 4,3 s e 9,3 s. A ênfase tem de
        # trocar junto com a imagem; no instante do áudio vira um segundo pulo (o "choppy" das emendas).
        ranges = [{"start": 10.0, "end": 14.0}, {"start": 15.0, "end": 20.0}, {"start": 21.0, "end": 27.0}]
        edl = {"ranges": ranges, "total_duration_s": 15.0, "jcut_timeline": ce.timeline(ranges)}
        clip = {"id": "c", "title": "t", "presentation": {
            "zoom": {"mode": "marked", "alternate": True, "intensity": 25, "effect": "fixo"},
            "joins": {"mode": "j", "ms": 300}}}
        auto = [z for z in build_shortform_edit_data(clip, edl, [], {"elements": {}})["zoomCuts"] if z.get("auto")]
        self.assertEqual([(z["start"], z["end"]) for z in auto], [(4.3, 9.3)])
        clip["presentation"]["joins"] = {"mode": "none", "ms": 0}
        auto = [z for z in build_shortform_edit_data(clip, edl, [], {"elements": {}})["zoomCuts"] if z.get("auto")]
        self.assertEqual([(z["start"], z["end"]) for z in auto], [(4.0, 9.0)])

    def test_set_zoom_maps_legacy_cuts_mode(self):
        clip = {"presentation": {"zoom": {"mode": "cuts"}}}
        z = ce.zoom_of(clip)
        self.assertEqual((z["mode"], z["alternate"]), ("marked", True))


class TestFramingTrack(unittest.TestCase):
    def test_track_at_and_remap_jump_with_the_picture(self):
        pts = [{"ts": 10.0, "cx": 0.2, "cy": 0.3}, {"ts": 11.999, "cx": 0.2, "cy": 0.3},
               {"ts": 12.0, "cx": 0.8, "cy": 0.4}, {"ts": 20.0, "cx": 0.8, "cy": 0.4}]
        self.assertAlmostEqual(framing.track_at(pts, 11.5), 0.2)
        self.assertAlmostEqual(framing.track_at(pts, 15.0), 0.8)  # troca de câmera é seca, sem deslizar
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)
            pdir = ce.preview_dir(job, "c")
            pdir.mkdir(parents=True)
            write_json(pdir / "track-source.json", {"engine": framing.ENGINE, "start": 10, "end": 20, "points": pts})
            out = ce._remap_track(job, "c", [{"start": 10.0, "end": 11.0}, {"start": 14.0, "end": 16.0}])
        # Emenda em 1,0 s de saída: antes dela, 0,2; depois, 0,8 (pula junto com a imagem).
        # Motor 4: cada ponto leva também o rosto (fx), o olhar (gz) e se é plano aberto (wide).
        self.assertEqual(out[0], {"t": 0.0, "cx": 0.2, "cy": 0.3, "fx": 0.2, "gz": 0, "wide": 0})
        before = [p for p in out if p["t"] < 1.0]
        after = [p for p in out if p["t"] >= 1.0]
        self.assertTrue(all(p["cx"] == 0.2 for p in before) and all(p["cx"] == 0.8 for p in after))

    def test_cluster_uses_head_offset_from_refined_samples(self):
        refined = {"bx": 0.45, "height": 0.8, "top": 0.1, "head": [0.33, 0.1, 0.45, 0.4]}  # cabeça à esquerda
        plain = {"bx": 0.47, "height": 0.8, "top": 0.1, "head": None}
        people = framing._cluster([[refined], [plain], [plain]])
        self.assertEqual(len(people), 1)
        self.assertAlmostEqual(people[0].cx, 0.47 - 0.06, places=3)  # corpo puxado pelos braços, corrigido pela cabeça

    def test_small_background_people_do_not_count(self):
        big = {"bx": 0.3, "height": 0.8, "top": 0.1, "head": None}
        small = {"bx": 0.8, "height": 0.35, "top": 0.5, "head": None}
        people = framing._cluster([[big, small]] * 3)
        self.assertEqual([round(p.cx, 2) for p in people], [0.3])


class TestWordFix(unittest.TestCase):
    def test_fix_word_changes_captions_and_undo_restores(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = panel_tests.TestReviewPanelB2._build_fixture_job(None, Path(tmp))  # type: ignore[arg-type]
            cid = "clip-01"
            words = ce.clip_words(job, cid)["words"]
            w = next(x for x in words if x["state"] == "in")
            snaps = ce.history_record(job, [cid], "palavra")
            ce.fix_word(job, cid, w["seg"], w["wi"], "  Corrigida  ")
            ce.history_commit(job, snaps)
            fixed = next(x for x in ce.clip_words(job, cid)["words"] if (x["seg"], x["wi"]) == (w["seg"], w["wi"]))
            self.assertEqual((fixed["text"], fixed["fixed"]), ("Corrigida", True))
            caps = read_json(ce.preview_dir(job, cid) / "captions.json")
            self.assertIn("Corrigida", str(caps))
            self.assertNotIn("Corrigida", (job / "transcript.json").read_text(encoding="utf-8"))  # a base não muda
            ce.history_step(job, cid)
            back = next(x for x in ce.clip_words(job, cid)["words"] if (x["seg"], x["wi"]) == (w["seg"], w["wi"]))
            self.assertEqual((back["text"], back["fixed"]), (w["text"], False))
            with self.assertRaises(ValueError):
                ce.fix_word(job, cid, w["seg"], w["wi"], "   ")


if __name__ == "__main__":
    unittest.main()


class TestPhraseAccents(unittest.TestCase):
    def test_phrase_segments_map_to_output_and_carry_look(self):
        ranges = [{"start": 10.0, "end": 14.0}, {"start": 15.0, "end": 20.0}]
        edl = {"ranges": ranges, "total_duration_s": 9.0, "jcut_timeline": ce.timeline(ranges)}
        clip = {"id": "c", "title": "t", "presentation": {
            "phraseSegments": [{"sourceStart": 13.0, "sourceEnd": 16.0}, {"sourceStart": 14.2, "sourceEnd": 14.8}],
            "textStyle": {"phrase": {"scale": 1.6, "anim": "pop", "blend": "overlay"}}}}
        ed = build_shortform_edit_data(clip, edl, [], {"elements": {}})
        # 13→14 fica (3→4 s), 14→15 é pausa removida, 15→16 vira 4→5 s; a frase inteira dentro da pausa some.
        self.assertEqual(ed["phrases"], [{"start": 3.0, "end": 5.0}])
        self.assertEqual(ed["phraseLook"]["anim"], "pop")

    def test_text_style_accepts_blend_and_phrase_and_rejects_unknown(self):
        ts = ce._merge_text_style({}, {"captions": {"blend": "screen", "emphBlend": "multiply"},
                                      "phrase": {"color": "#ffffff", "scale": 1.4, "anim": "impacto", "emphBlend": "overlay"}})
        self.assertEqual(ts["captions"], {"blend": "screen", "emphBlend": "multiply"})
        self.assertEqual(ts["phrase"]["anim"], "impacto")
        with self.assertRaises(ValueError):
            ce._merge_text_style({}, {"hook": {"blend": "brilho"}})
        with self.assertRaises(ValueError):
            ce._merge_text_style({}, {"phrase": {"anim": "girar"}})


class TestMotionSpec(unittest.TestCase):
    def test_motion_is_validated_and_clamped(self):
        ts = ce._merge_text_style({}, {
            "phrase": {"align": "justify", "perLine": 12, "motion": {
                "preset": "subida", "unit": "palavra", "sync": "fala",
                "in": {"dur": 9000, "curve": "expo", "stagger": 40, "mask": True, "state": {"y": 38, "opacity": 0, "zz": 3}},
                "out": {"dur": 260, "curve": "suave", "stagger": 0, "state": {"blur": 999}}}},
            "hook": {"align": "justify", "motion": {"unit": "linha", "in": {"state": {"x": -70}}}}})
        m = ts["phrase"]["motion"]
        self.assertEqual(m["in"]["dur"], 3000)
        self.assertEqual(m["in"]["state"], {"y": 38.0, "opacity": 0.0})
        self.assertEqual(m["out"]["state"], {"blur": 60})
        self.assertEqual((ts["phrase"]["align"], ts["phrase"]["perLine"]), ("justify", 8))
        self.assertEqual(ts["hook"]["motion"]["unit"], "linha")
        with self.assertRaises(ValueError):
            ce._merge_text_style({}, {"phrase": {"motion": {"unit": "frase"}}})
        with self.assertRaises(ValueError):
            ce._merge_text_style({}, {"hook": {"motion": {"in": {"curve": "mola"}}}})
        with self.assertRaises(ValueError):
            ce._merge_text_style({}, {"phrase": {"align": "meio"}})


class TestHideWord(unittest.TestCase):
    def test_hide_word_drops_it_from_captions_without_cutting(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = panel_tests.TestReviewPanelB2._build_fixture_job(None, Path(tmp))  # type: ignore[arg-type]
            cid = "clip-01"
            before = ce.clip_words(job, cid)["words"]
            w = next(x for x in before if x["state"] == "in")
            edl_before = ce.load_edl(job, ce._clip(read_json(ce._plan_path(job)), cid))["ranges"]
            ce.hide_words(job, cid, [(w["seg"], w["wi"])], True)
            after = next(x for x in ce.clip_words(job, cid)["words"] if (x["seg"], x["wi"]) == (w["seg"], w["wi"]))
            self.assertEqual((after["hidden"], after["text"], after["state"]), (True, w["text"], "in"))
            n_hidden = len(read_json(ce.preview_dir(job, cid) / "captions.json"))
            self.assertEqual(ce.load_edl(job, ce._clip(read_json(ce._plan_path(job)), cid))["ranges"], edl_before)
            ce.hide_words(job, cid, [(w["seg"], w["wi"])], False)
            back = next(x for x in ce.clip_words(job, cid)["words"] if (x["seg"], x["wi"]) == (w["seg"], w["wi"]))
            self.assertFalse(back["hidden"])
            self.assertEqual(len(read_json(ce.preview_dir(job, cid) / "captions.json")), n_hidden + 1)


class TestCoverLook(unittest.TestCase):
    def test_cover_look_validates_and_image_framing_stays_per_clip(self):
        ts = ce._merge_text_style({}, {"cover": {"imgScale": 9, "imgX": -12.5, "shade": 0.4, "scale": 1.5,
                                                 "align": "justify", "font": None, "startSec": 3}})
        self.assertEqual(ts["cover"], {"imgScale": 4.0, "imgX": -12.5, "shade": 0.4, "scale": 1.5, "align": "justify"})
        v = ce._visual_of({"presentation": {"textStyle": ts}})
        self.assertEqual(v["textStyle"]["cover"], {"shade": 0.4, "scale": 1.5, "align": "justify"})
        ed = build_shortform_edit_data({"id": "c", "title": "t", "presentation": {"textStyle": ts}},
                                       {"ranges": [{"start": 0.0, "end": 5.0}], "total_duration_s": 5.0}, [], {"elements": {}})
        self.assertEqual(ed["coverLook"]["imgScale"], 4.0)


class TestManyEmphasis(unittest.TestCase):
    def test_more_than_24_emphasis_words_pass_the_schema(self):
        import json
        import jsonschema
        schema = json.loads((Path(__file__).resolve().parents[1] / "clipforge" / "schemas" / "edit-plan.schema.json").read_text(encoding="utf-8"))
        sub = schema["$defs"]["clip"]["properties"]["presentation"]["properties"]["emphasisWords"]
        items = [{"segmentId": 1, "wordIndex": i, "word": "w", "sourceStart": float(i), "role": "core"} for i in range(60)]
        jsonschema.validate(items, sub)


class TestEditorialApprovalOnEdges(unittest.TestCase):
    def test_restored_clip_keeps_a_valid_human_decision_after_new_edges(self):
        from clipforge.gatekeeper import editorial_digest
        plan = {"source": {"path": "x.mp4"}}
        clip = {"id": "c", "version": 1, "source_start_seconds": 10.0, "source_end_seconds": 20.0,
                "reviews": [{"role": "A", "status": "passa", "blind_first_round": True}]}
        clip["human_editorial_approval"] = {"version": 1, "editorial_sha256": editorial_digest(plan, clip), "notes": "x"}
        clip["source_start_seconds"] = 12.0
        ce._refresh_editorial_approval(plan, clip, "Bordas ajustadas.")
        self.assertEqual(clip["human_editorial_approval"]["editorial_sha256"], editorial_digest(plan, clip))
        full = dict(clip, reviews=[{"role": r, "status": "passa", "blind_first_round": True} for r in "ABC"])
        full["source_start_seconds"] = 13.0
        ce._refresh_editorial_approval(plan, full, "Bordas ajustadas.")
        self.assertNotIn("human_editorial_approval", full)
