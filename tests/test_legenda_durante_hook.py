"""Painel › Legenda: ocultar a legenda enquanto o hook está na tela (textStyle.hook.hideCaptions, ajuste técnico)."""

import tempfile
import unittest
from pathlib import Path

from clipforge import clip_editor as ce
from clipforge.nle_session import build_shortform_edit_data
from clipforge.runtime import read_json
from tests.test_settings_transfer import CID, _clip, _job


class TestOcultarLegendaDuranteHook(unittest.TestCase):
    def test_liga_desliga_e_chega_na_composicao(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = _job(Path(tmp))
            ce.set_text_style(job, CID, {"hook": {"hideCaptions": True}})
            clip = _clip(job)
            self.assertIs(clip["presentation"]["textStyle"]["hook"]["hideCaptions"], True)
            data = build_shortform_edit_data(clip, {"total_duration_s": 20.0}, [], {"headline": "outline"})
            self.assertIs(data["hook"]["look"]["hideCaptions"], True)
            # Desligar volta ao padrão: a chave some (nada muda no que já existia).
            ce.set_text_style(job, CID, {"hook": {"hideCaptions": False}})
            self.assertNotIn("hideCaptions", _clip(job)["presentation"]["textStyle"]["hook"])
            ce.set_text_style(job, CID, {"hook": {"hideCaptions": True}})
            ce.set_text_style(job, CID, {"hook": {"hideCaptions": None}})
            self.assertNotIn("hideCaptions", _clip(job)["presentation"]["textStyle"]["hook"])

    def test_e_ajuste_tecnico_nao_tira_a_aprovacao(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = _job(Path(tmp))
            self.assertTrue(ce.technical_only(None, {"textStyle": {"hook": {"hideCaptions": True}}}, None))
            plan = read_json(ce._plan_path(job))
            self.assertEqual(len(plan["clips"]), 1)


if __name__ == "__main__":
    unittest.main()
