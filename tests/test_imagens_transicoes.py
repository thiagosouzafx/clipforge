"""Tela dividida com imagens da internet e transições com som (vindas da edvid), do painel ao render."""

import base64
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from clipforge import clip_editor as ce
from clipforge import media_search, transitions
from clipforge.nle_session import build_shortform_edit_data
from clipforge.runtime import read_json
from tests import test_review_and_contact_sheets as panel_tests

RANGES = [{"start": 10.0, "end": 14.0}, {"start": 20.0, "end": 26.0}]  # 10 s no corte, emenda em 4,0 s


def _png(w: int = 64, h: int = 40) -> bytes:
    """PNG válido só com a biblioteca padrão (o .venv do ClipForge não traz o Pillow)."""
    import struct
    import zlib

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes((200, 30, 60)) * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class _Resp:
    def __init__(self, data=None, body: bytes = b""):
        self._data, self.content = data, body

    def raise_for_status(self):
        return None

    def json(self):
        return self._data

    def iter_content(self, n):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TestTempo(unittest.TestCase):
    def test_fonte_e_corte_vao_e_voltam(self):
        self.assertEqual(transitions.src_to_out(RANGES, 21.0), 5.0)
        self.assertIsNone(transitions.src_to_out(RANGES, 16.0))  # trecho cortado
        self.assertEqual(transitions.out_to_src(RANGES, 5.0), 21.0)
        self.assertEqual(transitions.span_to_out(RANGES, 13.0, 21.0), (3.0, 5.0))  # o meio cortado some

    def test_janela_de_imagem_vira_segundos_do_corte(self):
        clip = {"presentation": {"imageSegments": [
            {"id": "a", "sourceStart": 12.0, "sourceEnd": 21.0, "src": "_trabalho/imagens/c/x.jpg", "layout": "bottom", "credit": "Fulano"},
            {"id": "b", "sourceStart": 15.0, "sourceEnd": 16.0, "src": "y.jpg"},  # inteira fora do corte
        ]}}
        ims = transitions.image_windows(clip, RANGES)
        self.assertEqual(ims, [{"ref": "a", "src": "_trabalho/imagens/c/x.jpg", "start": 2.0, "end": 5.0,
                                "layout": "bottom", "credit": "Fulano"}])
        ed = build_shortform_edit_data(clip, {"ranges": RANGES, "total_duration_s": 10.0}, [], {"elements": {}})
        self.assertEqual(ed["images"], ims)


class TestPontosDeTransicao(unittest.TestCase):
    def test_desligado_sem_marcas_nao_gera_nada(self):
        self.assertEqual(transitions.points({}, RANGES), [])

    def test_imagens_cameras_emendas_e_marcas_com_espaco_e_som(self):
        clip = {"presentation": {
            "imageSegments": [{"id": "a", "sourceStart": 11.0, "sourceEnd": 13.0, "src": "x.jpg"}],
            "transitions": {"effect": "whip", "at": {"images": True, "cameras": True, "cuts": True},
                            "volume": 50, "marks": [{"source": 24.0, "effect": "glitch"}]},
        }}
        pts = transitions.points(clip, RANGES, cams=[22.0, 22.5])
        got = [(p["at"], p["effect"], p["kind"]) for p in pts]
        # imagem em 1,0 e 3,0; emenda em 4,0 (2,5 s de folga não cabe junto da imagem? 1,0 s de distância: sai);
        # câmera em 6,0 (a de 6,5 fica perto demais); marca em 8,0 com o próprio efeito.
        self.assertEqual(got, [(1.0, "whip", "images"), (3.0, "whip", "images"), (6.0, "whip", "cameras"),
                               (8.0, "glitch", "mark")])
        self.assertEqual(pts[0]["sound"], "swish")  # automático combina com o efeito
        self.assertEqual(pts[0]["src"], "sfx/transicoes/swish.mp3")
        self.assertEqual(pts[0]["volume"], 0.5)
        self.assertEqual(pts[-1]["sound"], "glitch")

    def test_sem_som_e_arquivos_de_som_existem(self):
        clip = {"presentation": {"transitions": {"effect": "flash", "sound": "none", "at": {"cuts": True}}}}
        pts = transitions.points(clip, RANGES)
        self.assertEqual([(p["at"], "src" in p) for p in pts], [(4.0, False)])
        root = Path(__file__).resolve().parent.parent / "public" / "sfx" / "transicoes"
        for name in transitions.SOUNDS:
            self.assertTrue((root / f"{name}.mp3").is_file(), name)

    def test_ajuste_do_painel_valida(self):
        cur = transitions.config_of({})
        out = transitions.clean_patch(cur, {"effect": "zoom", "volume": 250, "at": {"cameras": True, "x": True}})
        self.assertEqual((out["effect"], out["volume"], out["at"]["cameras"], "x" in out["at"]), ("zoom", 100, True, False))
        with self.assertRaises(ValueError):
            transitions.clean_patch(cur, {"effect": "explosao"})
        with self.assertRaises(ValueError):
            transitions.clean_patch(cur, {"sound": "trovao"})


class TestBuscaDeImagens(unittest.TestCase):
    def test_openverse_archive_e_unsplash_viram_candidatas_com_miniatura(self):
        def fake_get(url, params=None, headers=None, timeout=None, **kw):
            if "openverse" in url:
                return _Resp({"results": [{"url": "https://live.staticflickr.com/a.jpg", "thumbnail": "https://api.openverse.org/t/1",
                                           "creator": "Ana", "license": "by-sa", "license_version": "2.0",
                                           "foreign_landing_url": "https://flickr.com/p/1"},
                                          {"url": "https://x.org/logo.svg"}]})
            if "advancedsearch" in url:
                return _Resp({"response": {"docs": [{"identifier": "jerusalem1890", "creator": ["Library of Congress"],
                                                     "licenseurl": "http://creativecommons.org/publicdomain/mark/1.0/"}]}})
            if "unsplash" in url:
                self.assertEqual(headers["Authorization"], "Client-ID k")
                return _Resp({"results": [{"urls": {"regular": "https://images.unsplash.com/r", "small": "https://images.unsplash.com/s"},
                                           "user": {"name": "Bo"}, "links": {"html": "https://unsplash.com/p", "download_location": "https://api.unsplash.com/d"}}]})
            raise AssertionError(url)

        with mock.patch.object(media_search.requests, "get", side_effect=fake_get), \
                mock.patch.object(media_search, "_load_env_vars", return_value={"UNSPLASH_ACCESS_KEY": "k"}):
            res = media_search.search_candidates("jerusalém", sources=["openverse", "archive", "unsplash", "pexels"])
        by = {i["source"]: i for i in res["items"]}
        self.assertEqual(by["openverse"]["license"], "CC BY-SA 2.0")
        self.assertEqual(by["openverse"]["thumb"], "https://api.openverse.org/t/1")
        self.assertEqual(by["archive"]["url"], "archive:jerusalem1890")
        self.assertEqual(by["archive"]["license"], "domínio público")
        self.assertEqual(by["unsplash"]["credit"], "Bo / Unsplash")
        self.assertEqual(len([i for i in res["items"] if i["source"] == "openverse"]), 1)  # SVG fica fora
        self.assertIn("PEXELS_API_KEY", res["errors"]["pexels"])  # sem chave: diz o que falta

    def test_fonte_fora_do_ar_nao_derruba_as_outras(self):
        def fake_get(url, **kw):
            if "openverse" in url:
                raise media_search.requests.ConnectionError("sem rede")
            return _Resp({"response": {"docs": [{"identifier": "x"}]}})

        with mock.patch.object(media_search.requests, "get", side_effect=fake_get):
            res = media_search.search_candidates("x", sources=["openverse", "archive"])
        self.assertEqual([i["source"] for i in res["items"]], ["archive"])
        self.assertIn("openverse", res["errors"])

    def test_download_recusa_o_que_nao_e_imagem_e_escolhe_arquivo_do_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(media_search.requests, "get", return_value=_Resp(body=b"<html>nope</html>")):
                with self.assertRaises(ValueError):
                    media_search.download_image({"url": "https://x.org/a.jpg"}, Path(tmp) / "a")

            def fake_get(url, **kw):
                if "metadata" in url:
                    return _Resp({"files": [{"name": "a_thumb.jpg", "size": "100"}, {"name": "big photo.jpg", "size": "5000"},
                                            {"name": "small.png", "size": "900"}]})
                self.assertEqual(url, "https://archive.org/download/id1/big%20photo.jpg")
                return _Resp(body=_png())

            with mock.patch.object(media_search.requests, "get", side_effect=fake_get):
                out = media_search.download_image({"url": "archive:id1", "source": "archive"}, Path(tmp) / "b")
            self.assertEqual(out.suffix, ".png")


class TestPainel(unittest.TestCase):
    def _job(self, tmp):
        return panel_tests.TestReviewPanelB2._build_fixture_job(None, Path(tmp))  # type: ignore[arg-type]

    def test_imagem_enviada_entra_no_corte_e_nas_props_e_some_ao_tirar(self):
        with tempfile.TemporaryDirectory() as tmp:
            job, cid = self._job(tmp), "clip-01"
            data = "data:image/png;base64," + base64.b64encode(_png()).decode()
            res = ce.add_image(job, cid, {"upload": {"name": "minha.png", "data": data}, "at": 1.0, "dur": 2.0, "layout": "bottom"})
            seg = res["image"]
            self.assertTrue((job / seg["src"]).is_file())
            self.assertTrue(seg["src"].startswith("_trabalho/imagens/clip-01/"))
            props = ce.player_props(job, cid)
            ims = props["editData"]["images"]
            self.assertEqual(len(ims), 1)
            self.assertEqual(ims[0]["layout"], "bottom")
            self.assertAlmostEqual(ims[0]["end"] - ims[0]["start"], 2.0, places=1)
            ce.update_image(job, cid, seg["id"], {"layout": "full"})
            self.assertEqual(ce.player_props(job, cid)["editData"]["images"][0]["layout"], "full")
            ce.update_image(job, cid, seg["id"], {"remove": True})
            self.assertEqual(ce.player_props(job, cid)["editData"]["images"], [])
            with self.assertRaises(ValueError):
                ce.add_image(job, cid, {"upload": {"name": "x.txt", "data": base64.b64encode(b"oi").decode()}, "at": 0})

    def test_transicoes_do_painel_chegam_nas_props(self):
        with tempfile.TemporaryDirectory() as tmp:
            job, cid = self._job(tmp), "clip-01"
            ce.set_transitions(job, cid, {"effect": "flash", "at": {"images": True}})
            self.assertEqual(ce.player_props(job, cid)["transitions"], [])  # sem imagem, nada automático
            ce.mark_transition(job, cid, 1.5)
            pts = ce.player_props(job, cid)["transitions"]
            self.assertEqual([(round(p["at"], 1), p["effect"], p["kind"]) for p in pts], [(1.5, "flash", "mark")])
            ce.mark_transition(job, cid, 1.6, remove=True)  # perto da marcada: tira
            self.assertEqual(ce.player_props(job, cid)["transitions"], [])
            plan = read_json(job / "edit-plan.json")
            clip = next(c for c in plan["clips"] if c["id"] == cid)
            self.assertEqual(clip["presentation"]["transitions"]["effect"], "flash")

    def test_tira_uma_automatica_no_cursor_e_restaura(self):
        with tempfile.TemporaryDirectory() as tmp:
            job, cid = self._job(tmp), "clip-01"
            data = "data:image/png;base64," + base64.b64encode(_png()).decode()
            ce.add_image(job, cid, {"upload": {"name": "a.png", "data": data}, "at": 1.0, "dur": 3.0, "layout": "top"})
            ce.set_transitions(job, cid, {"effect": "flash", "at": {"images": True}})

            def pts():
                return [(round(p["at"], 1), p["kind"]) for p in ce.player_props(job, cid)["transitions"]]

            self.assertEqual(pts(), [(1.0, "images"), (4.0, "images")])
            res = ce.mark_transition(job, cid, 1.2)  # tecla T perto de uma automática: tira só ela
            self.assertEqual(res["transition"], "skipped")
            self.assertEqual(pts(), [(4.0, "images")])
            self.assertEqual(ce.mark_transition(job, cid, 2.5)["transition"], "added")  # longe de tudo: marca
            self.assertEqual(pts(), [(2.5, "mark"), (4.0, "images")])
            self.assertEqual(ce.mark_transition(job, cid, 2.6, remove=True)["transition"], "removed")
            self.assertEqual(ce.mark_transition(job, cid, 3.9, remove=True)["transition"], "skipped")
            self.assertEqual(pts(), [])
            with self.assertRaises(ValueError):
                ce.mark_transition(job, cid, 2.0, remove=True)  # nada perto
            plan = read_json(job / "edit-plan.json")
            skip = next(c for c in plan["clips"] if c["id"] == cid)["presentation"]["transitions"]["skip"]
            self.assertEqual(len(skip), 2)
            ce.set_transitions(job, cid, {"skip": []})  # Restaurar automáticas
            self.assertEqual(pts(), [(1.0, "images"), (4.0, "images")])
            with self.assertRaises(ValueError):
                ce.set_transitions(job, cid, {"skip": [{"source": 11.0}]})

    def test_skip_vale_em_tempo_de_fonte_e_nao_tira_marcada(self):
        clip = {"presentation": {
            "imageSegments": [{"id": "a", "sourceStart": 11.0, "sourceEnd": 13.0, "src": "x.jpg"}],
            "transitions": {"effect": "flash", "at": {"images": True, "cuts": True},
                            "marks": [{"source": 11.1}], "skip": [{"source": 13.0}, {"source": 20.0}]}}}
        got = [(p["at"], p["kind"]) for p in transitions.points(clip, RANGES)]
        self.assertEqual(got, [(1.1, "mark")])  # 13,0 (saída da imagem) e 20,0 (emenda em 4,0 s) tiradas


if __name__ == "__main__":
    unittest.main()
