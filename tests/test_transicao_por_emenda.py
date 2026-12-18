"""Transição escolhida por emenda (clique na linha entre blocos na timeline, estilo NLE)."""

import tempfile
import unittest
from pathlib import Path

from clipforge import clip_editor as ce
from clipforge import transitions as tr
from tests.test_settings_transfer import CID, _clip, _job

RANGES = [{"start": 10.0, "end": 14.0}, {"start": 15.0, "end": 19.0}, {"start": 19.0, "end": 23.0}]


def _clip_with(cfg=None, images=None):
    pres = {}
    if cfg is not None:
        pres["transitions"] = cfg
    if images:
        pres["imageSegments"] = images
    return {"presentation": pres}


class TestBoundaries(unittest.TestCase):
    def test_lista_emendas_e_divisoes_com_estado(self):
        bs = tr.boundaries(_clip_with(), RANGES)
        self.assertEqual([(b["at"], b["kinds"], b["state"]) for b in bs], [(4.0, ["cut"], "none"), (8.0, ["split"], "none")])
        self.assertEqual(bs[0]["source"], 15.0)
        auto = tr.boundaries(_clip_with({"effect": "glitch", "at": {"cuts": True, "images": False}}), RANGES)
        self.assertEqual(auto[0]["state"], "auto")
        self.assertEqual(auto[0]["effect"], "glitch")

    def test_imagem_e_camera_viram_pontos(self):
        img = [{"id": "i1", "src": "x.jpg", "sourceStart": 11.0, "sourceEnd": 13.0}]
        bs = tr.boundaries(_clip_with(images=img), RANGES, cams=[17.0])
        self.assertEqual([(b["at"], b["kinds"]) for b in bs],
                         [(1.0, ["image"]), (3.0, ["image"]), (4.0, ["cut"]), (6.0, ["camera"]), (8.0, ["split"])])

    def test_escolher_tirar_e_voltar_ao_automatico(self):
        cfg = tr.config_of(_clip_with({"effect": "flash", "at": {"cuts": True, "images": False}}))
        # Efeito próprio com som e volume só naquele ponto.
        cfg = tr.set_boundary(cfg, RANGES, 4.0, {"effect": "whip", "sound": "zip", "volume": 80})
        clip = _clip_with(cfg)
        pts = tr.points(clip, RANGES)
        at4 = [p for p in pts if abs(p["at"] - 4.0) < 0.01][0]
        self.assertEqual((at4["effect"], at4["sound"], at4["volume"], at4["kind"]), ("whip", "zip", 0.8, "mark"))
        b = tr.boundaries(clip, RANGES)[0]
        self.assertEqual((b["state"], b["effect"], b["sound"], b["volume"]), ("mark", "whip", "zip", 80))
        # Trocar só o volume mantém efeito e som.
        cfg = tr.set_boundary(cfg, RANGES, 4.0, {"effect": "whip", "volume": 20})
        self.assertEqual(cfg["marks"], [{"source": 15.0, "effect": "whip", "sound": "zip", "volume": 20}])
        # "Sem" tira só este ponto.
        cfg = tr.set_boundary(cfg, RANGES, 4.0, {"effect": "off"})
        self.assertEqual(cfg["marks"], [])
        self.assertFalse(any(abs(p["at"] - 4.0) < 0.3 for p in tr.points(_clip_with(cfg), RANGES)))
        self.assertEqual(tr.boundaries(_clip_with(cfg), RANGES)[0]["state"], "off")
        # Automática devolve a regra do corte.
        cfg = tr.set_boundary(cfg, RANGES, 4.0, {"effect": "auto"})
        self.assertEqual((cfg["marks"], cfg["skip"]), ([], []))
        self.assertEqual(tr.boundaries(_clip_with(cfg), RANGES)[0]["state"], "auto")
        with self.assertRaises(ValueError):
            tr.set_boundary(cfg, RANGES, 4.0, {"effect": "explode"})

    def test_marca_vai_na_troca_de_imagem_com_j_cut(self):
        cfg = tr.set_boundary(tr.config_of(_clip_with()), RANGES, 4.0, {"effect": "flash"})
        pts = tr.points(_clip_with(cfg), RANGES, joins={"mode": "j", "ms": 200})
        cut = tr._video_cuts(RANGES, {"mode": "j", "ms": 200})[0]
        self.assertNotAlmostEqual(cut, 4.0, places=2)
        self.assertEqual([p["at"] for p in pts], [cut])


class TestNoPainel(unittest.TestCase):
    def test_emenda_pela_api_do_painel_e_tecnico(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = _job(Path(tmp))
            (s, e), = [(r["start"], r["end"]) for r in ce.load_edl(job, _clip(job))["ranges"]]
            t = ce._frame(s + (e - s) / 2)
            ce.set_split(job, CID, t)
            words = ce.clip_words(job, CID)
            self.assertEqual([b["kinds"] for b in words["boundaries"]], [["split"]])
            at = words["boundaries"][0]["at"]
            res = ce.set_boundary_transition(job, CID, at, {"effect": "glitch"})
            self.assertTrue(res["ok"])
            marks = _clip(job)["presentation"]["transitions"]["marks"]
            self.assertEqual(marks, [{"source": t, "effect": "glitch"}])
            self.assertEqual(ce.clip_words(job, CID)["boundaries"][0]["state"], "mark")
            pts = tr.points_for_job(job, CID)
            self.assertEqual([(p["effect"], round(p["at"], 2)) for p in pts], [("glitch", round(at, 2))])



class TestSemTransicaoPorPadrao(unittest.TestCase):
    def test_corte_novo_sai_sem_transicao(self):
        from clipforge.clip_editor import load_preset
        from clipforge.nle_session import style_from_presentation

        self.assertEqual(tr.config_of({"presentation": {}})["effect"], "off")
        self.assertEqual(tr.points({"presentation": {}}, RANGES), [])
        # Nem o flash antigo dos cortes: só liga se o usuário ligar.
        self.assertFalse(style_from_presentation({"presentation": {"editStyle": {"style": "virada"}}})["elements"]["flashCut"])
        self.assertFalse((load_preset(Path("."), "ivp-culto")["style"].get("elements") or {}).get("flashCut", False))
        saved = {"presentation": {"shortformStyle": {"elements": {"flashCut": True}}}}
        self.assertTrue(style_from_presentation(saved)["elements"]["flashCut"])  # escolha do usuário fica

if __name__ == "__main__":
    unittest.main()
