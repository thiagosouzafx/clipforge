"""Divisão manual de bloco na timeline (tecla S): dois blocos colados, nada sai do corte, sobrevive a recálculos."""

import tempfile
import unittest
from pathlib import Path

from clipforge import clip_editor as ce
from clipforge.finishing import build_timeline_map, merge_contiguous
from clipforge.runtime import read_json, write_json
from tests.test_settings_transfer import CID, _clip, _job


def _ranges(job: Path) -> list[tuple[float, float]]:
    return [(r["start"], r["end"]) for r in ce.load_edl(job, _clip(job))["ranges"]]


class TestDivisaoDeBloco(unittest.TestCase):
    def test_divide_sem_tirar_nada_e_junta_de_novo(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = _job(Path(tmp))
            (s, e), = _ranges(job)
            t = ce._frame(s + (e - s) / 2)
            ce.set_split(job, CID, t)
            self.assertEqual(_ranges(job), [(s, t), (t, e)])
            clip = _clip(job)
            self.assertEqual(clip["presentation"]["splits"], [t])
            self.assertEqual(len(clip["presentation"]["sourceIntervals"]), 2)
            self.assertAlmostEqual(clip["duration_seconds"], round(e - s, 3), places=2)
            words = ce.clip_words(job, CID)
            self.assertEqual(words["gaps"], [])  # não aparece como trecho removido
            ce.set_split(job, CID, t, remove=True)
            self.assertEqual(_ranges(job), [(s, e)])
            self.assertNotIn("splits", _clip(job)["presentation"])
            with self.assertRaises(ValueError):
                ce.set_split(job, CID, t, remove=True)

    def test_nao_divide_perto_da_ponta(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = _job(Path(tmp))
            (s, _e), = _ranges(job)
            with self.assertRaises(ValueError):
                ce.set_split(job, CID, s + 0.05)

    def test_sobrevive_a_recalcular_pausas_e_restaurar_trecho(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = _job(Path(tmp))
            (s, e), = _ranges(job)
            t = ce._frame(s + (e - s) / 2)
            ce.set_split(job, CID, t)
            ce.set_silences(job, CID, True, 450)
            self.assertIn(t, [b for _a, b in _ranges(job)])
            ce.toggle_span(job, CID, t - 1.0, t - 0.5, True)
            ce.toggle_span(job, CID, t - 1.0, t - 0.5, False)
            self.assertIn(t, [b for _a, b in _ranges(job)])
            self.assertEqual(_clip(job)["presentation"]["splits"], [t])

    def test_corte_aprovado_continua_aprovado(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = _job(Path(tmp))
            plan = read_json(ce._plan_path(job))
            plan["clips"][0]["human_decision"] = "approved"
            write_json(ce._plan_path(job), plan)
            (s, e), = _ranges(job)
            res = ce.set_split(job, CID, ce._frame(s + (e - s) / 2))
            self.assertTrue(res.get("approval_kept"))
            self.assertEqual(_clip(job)["human_decision"], "approved")

    def test_master_monta_uma_fatia_so_nos_blocos_colados(self):
        ivs = [{"sourceStart": 10.0, "sourceEnd": 12.5}, {"sourceStart": 12.5, "sourceEnd": 15.0},
               {"sourceStart": 16.0, "sourceEnd": 18.0}]
        self.assertEqual([(i["sourceStart"], i["sourceEnd"]) for i in merge_contiguous(ivs)], [(10.0, 15.0), (16.0, 18.0)])
        t_map = build_timeline_map(ivs)
        self.assertEqual(len(t_map["slices"]), 2)
        self.assertAlmostEqual(t_map["total_duration_seconds"], 7.0, places=2)


if __name__ == "__main__":
    unittest.main()
