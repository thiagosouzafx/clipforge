"""J/L-cut seguro: até 2 s, mas só dentro do trecho cortado sem fala (a boca nunca mexe sem som)."""

import tempfile
import unittest
from pathlib import Path

from clipforge import clip_editor as ce
from clipforge import joins
from clipforge.runtime import read_json
from tests.test_settings_transfer import CID, _clip, _job

# Dois blocos com 2 s cortados no meio (12-14). No trecho cortado, uma palavra removida em 13.0-13.4.
RANGES = [{"start": 10.0, "end": 12.0}, {"start": 14.0, "end": 18.0}]
WORDS = [(10.2, 11.8), (13.0, 13.4), (14.1, 17.9)]


def _cores(words):
    return [joins._core(a, b) for a, b in words]


class TestRoom(unittest.TestCase):
    def test_espaco_sem_fala_de_cada_lado(self):
        room = joins.speech_room(RANGES, WORDS)[0]
        c0, c1 = joins._core(13.0, 13.4)
        self.assertEqual((room["t"], room["n"]), (12.0, 14.0))
        self.assertAlmostEqual(room["j"], c0 - 12.0 - joins.SPEECH_MARGIN, places=3)
        self.assertAlmostEqual(room["l"], 14.0 - c1 - joins.SPEECH_MARGIN, places=3)
        # Sem palavra no meio: o trecho cortado inteiro está livre.
        free = joins.speech_room(RANGES, [(10.2, 11.8), (14.1, 17.9)])[0]
        self.assertEqual((free["j"], free["l"]), (2.0, 2.0))

    def test_divisao_manual_nao_tem_trecho_cortado(self):
        room = joins.speech_room([{"start": 10.0, "end": 12.0}, {"start": 12.0, "end": 15.0}], WORDS)[0]
        self.assertIsNone(room["j"])
        self.assertIsNone(room["l"])


class TestPlan(unittest.TestCase):
    def _cfg(self, mode, ms, words=WORDS, ranges=RANGES):
        return {"mode": mode, "ms": ms, "room": joins.speech_room(ranges, words)}

    def test_limite_de_2s_e_corte_seco(self):
        self.assertEqual(joins.joins_of({"joins": {"mode": "j", "ms": 5000}})["ms"], 2000)
        self.assertEqual(joins.plan(RANGES, {"mode": "none", "ms": 800}), [])

    def test_j_para_antes_da_fala_cortada(self):
        it = joins.plan(RANGES, self._cfg("j", 2000))[0]
        self.assertEqual(it["why"], "fala")
        self.assertEqual(it["want_ms"], 2000)
        vr = joins.video_ranges(RANGES, self._cfg("j", 2000))
        # A imagem do 1º bloco estende só até antes da palavra removida: nenhuma boca mexendo sem som.
        start_of_removed_speech = _cores([(13.0, 13.4)])[0][0]
        self.assertLessEqual(vr[0][1], start_of_removed_speech - joins.SPEECH_MARGIN + 1e-6)
        self.assertGreater(vr[0][1], 12.0)

    def test_l_para_depois_da_fala_cortada(self):
        vr = joins.video_ranges(RANGES, self._cfg("l", 2000))
        end_of_removed_speech = _cores([(13.0, 13.4)])[0][1]
        self.assertGreaterEqual(vr[1][0], end_of_removed_speech + joins.SPEECH_MARGIN - 1e-6)
        self.assertLess(vr[1][0], 14.0)

    def test_trecho_livre_aplica_inteiro_e_respeita_o_bloco(self):
        cfg = self._cfg("j", 1500, words=[(10.2, 11.8), (14.1, 17.9)])
        it = joins.plan(RANGES, cfg)[0]
        self.assertEqual((it["ms"], it["why"]), (1500, None))
        # Pedir mais que o trecho cortado inteiro (2 s): limita pelo tamanho dele, não pela fala.
        it = joins.plan(RANGES, self._cfg("j", 2000, words=[(10.2, 11.8), (14.1, 17.9)]))[0]
        self.assertEqual(it["ms"], 2000)
        short_gap = [{"start": 10.0, "end": 12.0}, {"start": 12.5, "end": 16.0}]
        it = joins.plan(short_gap, self._cfg("j", 1200, words=[], ranges=short_gap))[0]
        self.assertEqual((it["ms"], it["why"]), (500, "curto"))
        # J longo num próximo bloco curto: ele fica com pelo menos 0,3 s de imagem.
        short = [{"start": 10.0, "end": 12.0}, {"start": 14.0, "end": 14.8}]
        it = joins.plan(short, self._cfg("j", 2000, words=[], ranges=short))[0]
        self.assertEqual(it["why"], "bloco")
        self.assertLessEqual(it["ms"], 500)

    def test_divisao_manual_desloca_em_sincronia(self):
        split = [{"start": 10.0, "end": 12.0}, {"start": 12.0, "end": 15.0}]
        cfg = self._cfg("j", 1000, ranges=split)
        it = joins.plan(split, cfg)[0]
        self.assertEqual((it["ms"], it["why"], it["contiguous"]), (1000, None, True))
        vr = joins.video_ranges(split, cfg)
        self.assertAlmostEqual(vr[0][1], vr[1][0])  # imagem contínua: a mesma posição da fonte dos dois lados

    def test_duracao_total_nao_muda(self):
        for mode in ("j", "l"):
            vr = joins.video_ranges(RANGES, self._cfg(mode, 2000))
            self.assertAlmostEqual(sum(b - a for a, b in vr), sum(r["end"] - r["start"] for r in RANGES), places=5)

    def test_plano_antigo_sem_room_usa_regra_antiga(self):
        it = joins.plan(RANGES, {"mode": "j", "ms": 2000})[0]
        self.assertEqual(it["why"], "antigo")
        self.assertEqual(it["ms"], 400)  # 25% de 2 s (bloco mais curto) = 500, teto antigo 400


class TestNoPainel(unittest.TestCase):
    def test_set_joins_guarda_room_e_resumo(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = _job(Path(tmp))
            (s, e), = [(r["start"], r["end"]) for r in ce.load_edl(job, _clip(job))["ranges"]]
            ce.set_split(job, CID, ce._frame(s + (e - s) / 2))
            ce.set_joins(job, CID, "j", 9000)
            j = _clip(job)["presentation"]["joins"]
            self.assertEqual((j["mode"], j["ms"]), ("j", 2000))
            self.assertEqual(len(j["room"]), 1)
            summ = ce.clip_words(job, CID)["joins"]
            self.assertEqual(summ["total"], 1)
            self.assertEqual(summ["items"][0]["contiguous"], True)
            # O padrão do projeto e o "usar em todos" levam só modo e tempo.
            self.assertEqual(ce._visual_of(_clip(job))["joins"], {"mode": "j", "ms": 2000})
            # Corte seco tira o room.
            ce.set_joins(job, CID, "none", 0)
            self.assertNotIn("room", read_json(ce._plan_path(job))["clips"][0]["presentation"]["joins"])


if __name__ == "__main__":
    unittest.main()
