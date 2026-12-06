import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.request

from clipforge.gatekeeper import Gatekeeper
from clipforge.next import detect
from clipforge.review_panel import create_review_server
from clipforge.runtime import read_json
from tests import test_review_and_contact_sheets as panel_tests
from clipforge.jobpaths import work

_http_json = panel_tests._http_json


class TestReviewBatchPhase1(unittest.TestCase):
    def test_batch_request_change_discard_and_next_adjust_phase(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = panel_tests.TestReviewPanelB2._build_fixture_job(None, root)  # type: ignore[arg-type]
            (job / "map.md").write_text("# mapa", encoding="utf-8")
            server = create_review_server(job, workspace=root / "ws", host="127.0.0.1", port=0)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                with urllib.request.urlopen(f"{base}/legacy") as resp:
                    self.assertIn("ClipForge Studio", resp.read().decode("utf-8"))

                code, batch = _http_json(f"{base}/api/batch")
                self.assertEqual(code, 200)
                clip = batch["clips"][0]
                self.assertEqual(clip["status"], "pendente")
                self.assertEqual(clip["title"], "Persistência")
                self.assertEqual(batch["progress"], {**batch["progress"], "total": 1, "approved": 0})
                self.assertEqual(detect(job)["phase"], "dress")
                # Sem fonte real o dress só grava edl/derivados; simulamos o registro do dress.
                (work(job, "preview") / "clip-01").mkdir(parents=True, exist_ok=True)
                (work(job, "preview") / "clip-01" / "edl.json").write_text('{"fps": 30, "ranges": []}', encoding="utf-8")
                (work(job, "preview") / "clip-01" / "edit-meta.json").write_text('{"dressed_version": 1}', encoding="utf-8")
                self.assertEqual(detect(job)["phase"], "approve")

                code, _ = _http_json(f"{base}/api/request-change", method="POST",
                                     body={"id": "clip-01", "note": "Começar na frase anterior, sem cortar a sílaba."})
                self.assertEqual(code, 200)
                raw = (job / "ajustes-pedidos.json").read_bytes()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
                self.assertIn("sílaba".encode("utf-8"), raw)
                _, batch = _http_json(f"{base}/api/batch")
                self.assertEqual(batch["clips"][0]["status"], "ajuste_pedido")
                state = detect(job)
                self.assertEqual(state["phase"], "adjust")
                self.assertEqual(state["clips"], ["clip-01"])

                # A versão do corte avançar fecha o pedido.
                plan = read_json(job / "edit-plan.json")
                plan["clips"][0]["version"] = 2
                (job / "edit-plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
                self.assertEqual(detect(job)["phase"], "dress")  # versão nova (IA ajustou) volta a ser vestida

                code, _ = _http_json(f"{base}/api/discard", method="POST", body={"id": "clip-01"})
                self.assertEqual(code, 200)
                plan = read_json(job / "edit-plan.json")
                self.assertEqual(plan["clips"][0]["status"], "withdrawn")
                Gatekeeper().validator.validate(plan)
                _, batch = _http_json(f"{base}/api/batch")
                self.assertEqual(batch["clips"][0]["status"], "descartado")
                self.assertEqual(batch["progress"]["total"], 0)

                code, err = _http_json(f"{base}/api/render-approved", method="POST", body={})
                self.assertEqual(code, 400)
                self.assertIn("Nenhum corte aprovado", err["error"])
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()


class TestClipEditorRanges(unittest.TestCase):
    def test_subtract_add_and_timeline(self) -> None:
        from clipforge.clip_editor import add_span, subtract_span, timeline

        ranges = [{"source": "main", "start": 10.0, "end": 20.0, "beat": "x"}]
        cut = subtract_span(ranges, 12.0, 13.0)
        self.assertEqual([(r["start"], r["end"]) for r in cut], [(10.0, 12.0), (13.0, 20.0)])
        tl = timeline(cut)
        self.assertEqual(tl[1]["video_start_in_output"], 2.0)
        back = add_span(cut, 12.0, 13.0, "x")
        self.assertEqual([(r["start"], r["end"]) for r in back], [(10.0, 20.0)])


class TestCurationOutputs(unittest.TestCase):
    def test_social_copy_and_highlight_edit_style_are_required(self):
        from clipforge.next import _publication_errors

        cta = "Assista ao episodio completo no Youtube (link na bio)"
        ok = ["um " * 26, ("dois " * 18) + cta]
        clip = {"title": "T", "presentation": {"openingHook": {"lines": ["CURTO"]}}}
        self.assertTrue(_publication_errors(clip))
        clip["social_copy"] = [p.strip() for p in ok]
        self.assertEqual(_publication_errors(clip), [])
        clip["social_copy"] = ["curto demais", ok[1].strip()]
        self.assertIn("25 a 30", _publication_errors(clip)[0])


class TestTextStyle(unittest.TestCase):
    def test_merge_and_clean(self):
        from clipforge import clip_editor as ce

        ts = ce._merge_text_style({}, {"hook": {"y": 30, "align": "left", "bogus": 1}, "captions": {"uppercase": True}})
        self.assertEqual(ts, {"hook": {"y": 30, "align": "left"}, "captions": {"uppercase": True}})
        ts = ce._merge_text_style(ts, {"hook": {"y": None}})
        self.assertEqual(ts["hook"], {"align": "left"})
        with self.assertRaises(ValueError):
            ce._merge_text_style({}, {"captions": {"font": "nao-existe.ttf"}})
        self.assertTrue(any(f["path"].endswith(".ttf") for f in ce.list_fonts()))

    def test_source_to_output(self):
        from clipforge.clip_editor import source_to_output

        ranges = [{"start": 10.0, "end": 12.0}, {"start": 13.0, "end": 15.0}]
        self.assertAlmostEqual(source_to_output(ranges, 11.0), 1.0)
        self.assertAlmostEqual(source_to_output(ranges, 14.0), 3.0)
        self.assertAlmostEqual(source_to_output(ranges, 12.5, prefer="next"), 2.0)


class TestManualCuts(unittest.TestCase):
    def test_spans_and_apply_manual(self):
        from clipforge import clip_editor as ce

        cuts = ce._spans_add([], 2.0, 3.0)
        cuts = ce._spans_add(cuts, 2.5, 4.0)
        self.assertEqual(cuts, [[2.0, 4.0]])
        self.assertEqual(ce._spans_sub(cuts, 2.5, 3.0), [[2.0, 2.5], [3.0, 4.0]])
        ranges = [{"start": 0.0, "end": 5.0, "source": "main"}, {"start": 6.0, "end": 9.0, "source": "main"}]
        out = ce.apply_manual(ranges, {"manual_cuts": [[2.0, 3.0]], "restored": [[5.0, 6.0]]}, "b")
        self.assertEqual([(r["start"], r["end"]) for r in out], [(0.0, 2.0), (3.0, 9.0)])


class TestSilenceNeverEatsWords(unittest.TestCase):
    def test_protect_words_restores_word_core_only(self):
        from clipforge import clip_editor as ce
        from clipforge import pauses

        # A energia removeu 12.0–13.5, mas a palavra "Onde" está em 12.6–12.9: o miolo volta, a pausa não.
        ranges = [{"start": 10.0, "end": 12.0, "source": "main"}, {"start": 13.5, "end": 16.0, "source": "main"}]
        words = [(10.5, 11.0), (12.6, 12.9), (14.0, 14.4)]
        self.assertEqual(ce.eaten_words(ranges, words, 10.0, 16.0), [(12.6, 12.9)])
        out = ce.protect_words(ranges, words, 10.0, 16.0, "b")
        self.assertEqual(ce.eaten_words(out, words, 10.0, 16.0), [])
        ca, cb = pauses.word_core(12.6, 12.9)
        kept = next(r for r in out if r["start"] <= ca <= r["end"])
        self.assertGreaterEqual(kept["end"], cb)
        # O silêncio fora da palavra continua cortado.
        self.assertFalse(any(r["start"] <= 13.3 <= r["end"] for r in out))

    def test_stretched_asr_word_does_not_reopen_pause(self):
        from clipforge import pauses

        # ASR esticou "dizendo," por cima de 0,8 s de pausa: só o miolo do começo é protegido.
        ca, cb = pauses.word_core(10.0, 11.2)
        self.assertLess(cb, 10.5)

    def test_energy_cuts_a_300ms_pause_between_speech(self):
        import numpy as np
        from clipforge import pauses

        sr = pauses.SR
        rng = np.random.default_rng(0)

        def speech(sec):
            t = np.arange(int(sr * sec)) / sr
            return (0.3 * np.sin(2 * np.pi * 180 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))).astype(np.float32)

        room = lambda sec: (0.004 * rng.standard_normal(int(sr * sec))).astype(np.float32)  # sala/reverb
        x = np.concatenate([speech(1.0), room(0.3), speech(1.0)])
        db = pauses.envelope_from_samples(x)
        words = [(0.1, 0.5), (0.5, 1.25), (1.32, 1.8), (1.9, 2.3)]  # "1.0–1.25" esticado pelo ASR
        for mp in (0.2, 0.15):
            cuts = pauses.plan_cuts(db, 0.0, 2.3, min_pause=mp, words=words)
            self.assertEqual(len(cuts), 1, cuts)
            a, b = cuts[0]
            self.assertLessEqual(a, 1.0 + pauses.PAD_AFTER + 0.04)
            self.assertGreaterEqual(b, 1.3 - pauses.PAD_BEFORE - 0.04)
        # Pausa menor que o mínimo fica.
        self.assertEqual(pauses.plan_cuts(db, 0.0, 2.3, min_pause=0.5, words=words), [])

    def test_manual_cut_wins_over_word(self):
        from clipforge import clip_editor as ce

        ranges = [{"start": 10.0, "end": 12.0, "source": "main"}, {"start": 13.5, "end": 16.0, "source": "main"}]
        self.assertEqual(ce.eaten_words(ranges, [(12.6, 12.9)], 10.0, 16.0, skip=[[12.0, 13.5]]), [])


class TestUndoHistory(unittest.TestCase):
    def test_undo_redo_text_style_and_noop_is_not_recorded(self):
        from clipforge import clip_editor as ce

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = panel_tests.TestReviewPanelB2._build_fixture_job(None, root)  # type: ignore[arg-type]
            cid = "clip-01"
            snaps = ce.history_record(job, [cid], "texto")
            ce.set_text_style(job, cid, {"captions": {"uppercase": True}})
            ce.history_commit(job, snaps)
            self.assertEqual(ce.history_counts(job, cid)["undo"], 1)
            # Ajuste que não muda nada não vira passo de desfazer.
            snaps = ce.history_record(job, [cid], "texto")
            ce.set_text_style(job, cid, {"captions": {"uppercase": True}})
            ce.history_commit(job, snaps)
            self.assertEqual(ce.history_counts(job, cid)["undo"], 1)

            ts = lambda: (ce._clip(read_json(job / "edit-plan.json"), cid).get("presentation") or {}).get("textStyle") or {}
            self.assertTrue(ts()["captions"]["uppercase"])
            ce.history_step(job, cid)
            self.assertNotIn("captions", ts())
            self.assertEqual(ce.history_counts(job, cid), {**ce.history_counts(job, cid), "undo": 0, "redo": 1})
            ce.history_step(job, cid, redo=True)
            self.assertTrue(ts()["captions"]["uppercase"])
            with self.assertRaises(ValueError):
                ce.history_step(job, cid, redo=True)


class TestJoinsAndZoom(unittest.TestCase):
    def test_jcut_shifts_only_the_picture_and_keeps_total(self):
        from clipforge.joins import video_ranges

        ranges = [{"start": 10.0, "end": 14.0}, {"start": 15.0, "end": 19.0}, {"start": 20.0, "end": 22.0}]
        tot = lambda sp: sum(b - a for a, b in sp)
        j = video_ranges(ranges, {"mode": "j", "ms": 200})
        self.assertAlmostEqual(tot(j), 10.0, places=5)
        self.assertAlmostEqual(j[0][1], 14.2, places=5)   # imagem do trecho 1 segura 200 ms sobre a fala do 2
        self.assertAlmostEqual(j[1][0], 15.2, places=5)
        l = video_ranges(ranges, {"mode": "l", "ms": 200})
        self.assertAlmostEqual(l[1][0], 14.8, places=5)   # imagem do 2 entra antes da fala
        self.assertAlmostEqual(tot(l), 10.0, places=5)
        # Limite: no máximo 25% do trecho mais curto (2 s → 0,5 s).
        big = video_ranges(ranges, {"mode": "j", "ms": 400})
        self.assertLessEqual(big[1][1] - 19.0, 0.5 + 1e-6)
        self.assertEqual(video_ranges(ranges, {"mode": "none", "ms": 200}), [(10.0, 14.0), (15.0, 19.0), (20.0, 22.0)])

    def test_zoom_modes_in_edit_data(self):
        from clipforge.nle_session import build_shortform_edit_data

        edl = {"ranges": [{"start": 10.0, "end": 14.0}, {"start": 15.0, "end": 19.0}, {"start": 20.0, "end": 24.0}],
               "jcut_timeline": [{"video_start_in_output": 0.0}, {"video_start_in_output": 4.0}, {"video_start_in_output": 8.0}],
               "total_duration_s": 12.0}
        style = {"elements": {"zoomCuts": True}, "captions": "simples"}
        clip = {"id": "c", "title": "t", "presentation": {}}
        zc = build_shortform_edit_data(clip, edl, [], style)["zoomCuts"]  # legado "todas as emendas" = intercalar
        self.assertEqual([(z["start"], z["end"]) for z in zc], [(4.0, 8.0)])
        clip["presentation"] = {"zoom": {"mode": "marked", "anchor": "face", "intensity": 15, "curve": "seco"},
                                "zoomSegments": [{"sourceStart": 15.0, "sourceEnd": 19.0}]}
        zc = build_shortform_edit_data(clip, edl, [], style)["zoomCuts"]
        self.assertEqual(len(zc), 1)
        self.assertEqual((zc[0]["start"], zc[0]["end"], zc[0]["scale"], zc[0]["anchor"], zc[0]["curve"]), (4.0, 8.0, 1.15, "face", "seco"))
        clip["presentation"]["zoom"]["mode"] = "off"
        self.assertEqual(build_shortform_edit_data(clip, edl, [], style)["zoomCuts"], [])


class TestTinyCutFilter(unittest.TestCase):
    def test_tiny_island_without_word_merges_removals_and_with_word_restores_smaller_gap(self):
        from clipforge import pauses

        spans = [(0.0, 2.0), (2.5, 2.6), (3.2, 5.0)]  # ilha de 0,1 s sem palavra
        out, ign = pauses.filter_tiny(spans, [(0.2, 1.8), (3.3, 4.9)], min_removal=0.12, min_keep=0.6)
        self.assertEqual(out, [(0.0, 2.0), (3.2, 5.0)])
        self.assertEqual(ign, 0)
        # Ilha com palavra: nunca sai; a menor remoção vizinha (0,3 s à esquerda) é desfeita.
        spans = [(0.0, 2.0), (2.3, 2.7), (3.5, 5.0)]
        out, ign = pauses.filter_tiny(spans, [(2.35, 2.65)], min_removal=0.12, min_keep=0.6)
        self.assertEqual(out, [(0.0, 2.7), (3.5, 5.0)])
        self.assertEqual(ign, 1)
        # Remoção menor que o mínimo depois das folgas é desfeita.
        out, ign = pauses.filter_tiny([(0.0, 1.0), (1.08, 3.0)], [], min_removal=0.12, min_keep=0.0)
        self.assertEqual((out, ign), ([(0.0, 3.0)], 1))
