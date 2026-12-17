"""Trilha sonora escolhida no painel: biblioteca da máquina, cópia para o job, offset deslizante, render e desfazer."""

import math
import os
import shutil
import struct
import tempfile
import threading
import unittest
import urllib.request
import wave
from pathlib import Path
from unittest import mock

from clipforge import clip_editor as ce
from clipforge import soundtracks
from clipforge.gatekeeper import Gatekeeper
from clipforge.nle_session import _merge_manual_visuals
from clipforge.review_panel import create_review_server
from clipforge.runtime import read_json
from tests import test_review_and_contact_sheets as panel_tests

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _wav(path: Path, seconds: float = 6.0, rate: int = 8000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 9.0))) for i in range(int(seconds * rate))))
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.home = root / "home"
        self.env = mock.patch.dict(os.environ, {"CLIPFORGE_HOME_DIR": str(self.home), "CLIPFORGE_TRILHAS_DIR": ""})
        self.env.start()
        self.repo = mock.patch.object(soundtracks, "REPO", root / "repo-sem-trilhas")
        self.repo.start()
        self.track = _wav(self.home / "trilhas" / "Leve_e_calma.wav")
        self.job = panel_tests.TestReviewPanelB2._build_fixture_job(None, root)  # type: ignore[arg-type]

    def tearDown(self):
        self.repo.stop()
        self.env.stop()
        self.tmp.cleanup()

    def clip(self):
        return next(c for c in read_json(self.job / "edit-plan.json")["clips"] if c["id"] == "clip-01")


class TestBiblioteca(Base):
    def test_lista_so_audio_com_duracao_e_cria_a_pasta(self):
        (self.home / "trilhas" / "leia-me.txt").write_text("x", encoding="utf-8")
        tracks = soundtracks.list_tracks()
        self.assertEqual([t["id"] for t in tracks], ["Leve_e_calma.wav"])
        self.assertEqual(tracks[0]["name"], "Leve e calma")
        self.assertAlmostEqual(tracks[0]["duration"], 6.0, places=1)
        with self.assertRaises(ValueError):
            soundtracks.resolve("../fora.wav")
        with self.assertRaises(ValueError):
            soundtracks.resolve("nao-existe.mp3")

    @unittest.skipUnless(HAS_FFMPEG, "precisa do ffmpeg")
    def test_waveform_da_trilha_em_cache(self):
        w = soundtracks.waveform(self.track)
        self.assertEqual(w["peaksPerSec"], 20)
        self.assertGreater(len(w["max"]), 100)
        self.assertTrue(any((self.home / "cache" / "trilhas").glob("*.wave.json")))


    def test_mesma_trilha_em_duas_pastas_aparece_uma_vez_e_a_do_usuario_vale(self):
        repo_dir = Path(self.tmp.name) / "repo-com-trilhas" / "trilhas"
        _wav(repo_dir / "Leve_e_calma.wav", seconds=3.0)
        _wav(repo_dir / "Outra.wav", seconds=2.0)
        with mock.patch.object(soundtracks, "REPO", repo_dir.parent):
            tracks = soundtracks.list_tracks()
            self.assertEqual([t["id"] for t in tracks], ["Leve_e_calma.wav", "Outra.wav"])
            self.assertAlmostEqual(tracks[0]["duration"], 6.0, places=1)
            self.assertEqual(soundtracks.resolve("Leve_e_calma.wav"), self.track)

    @unittest.skipUnless(HAS_FFMPEG, "precisa do ffmpeg")
    def test_mp4_so_de_audio_entra_e_vira_m4a_no_job(self):
        import subprocess

        lib = self.home / "trilhas"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(self.track), "-c:a", "aac", str(lib / "Meta.mp4")],
                       check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=2",
                        "-i", str(self.track), "-shortest", "-c:v", "libx264", "-c:a", "aac", str(lib / "Video.mp4")],
                       check=True)
        ids = [t["id"] for t in soundtracks.list_tracks()]
        self.assertIn("Meta.mp4", ids)
        self.assertNotIn("Video.mp4", ids)
        rel, dur = soundtracks.stage(self.job, "Meta.mp4")
        self.assertEqual(rel, "_trabalho/trilhas/Meta.mp4.m4a")
        self.assertAlmostEqual(dur, 6.0, delta=0.2)
        kinds = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0",
                                str(self.job / rel)], capture_output=True, text=True).stdout.split()
        self.assertEqual(kinds, ["audio"])
        self.assertGreater(len(soundtracks.waveform(lib / "Meta.mp4")["max"]), 100)
        ce.set_soundtrack(self.job, "clip-01", {"track": "Meta.mp4"})
        st = self.clip()["presentation"]["soundtrack"]
        self.assertEqual((st["track"], st["file"]), ("Meta.mp4", "_trabalho/trilhas/Meta.mp4.m4a"))


class TestNoCorte(Base):
    def test_escolher_copia_para_o_job_e_chega_nas_props_com_offset(self):
        ce.set_soundtrack(self.job, "clip-01", {"track": "Leve_e_calma.wav"})
        st = self.clip()["presentation"]["soundtrack"]
        self.assertEqual(st["file"], "_trabalho/trilhas/Leve_e_calma.wav")
        self.assertTrue((self.job / st["file"]).is_file())
        self.assertEqual((st["enabled"], st["offset"], st["volume"]), (True, 0.0, soundtracks.DEFAULT_VOLUME))
        ce.set_soundtrack(self.job, "clip-01", {"offset": 2.5, "volume": 20})
        ed = ce.player_props(self.job, "clip-01")["editData"]["soundtrack"]
        self.assertEqual(ed["file"], "_trabalho/trilhas/Leve_e_calma.wav")
        self.assertEqual((ed["offset"], ed["volume"]), (2.5, 0.2))
        self.assertAlmostEqual(ed["duration"], 6.0, places=1)
        ce.set_soundtrack(self.job, "clip-01", {"offset": 99})  # não passa do fim da trilha
        self.assertAlmostEqual(self.clip()["presentation"]["soundtrack"]["offset"], 5.0, places=1)
        ce.set_soundtrack(self.job, "clip-01", {"enabled": False})
        self.assertEqual(ce.player_props(self.job, "clip-01")["editData"]["soundtrack"], {"enabled": False})

    def test_ajuste_tecnico_e_job_em_outro_pc(self):
        self.assertTrue(ce.technical_only(None, {"soundtrack": {"file": "x"}}, None))
        ce.set_soundtrack(self.job, "clip-01", {"track": "Leve_e_calma.wav"})
        self.track.unlink()  # outro PC sem a trilha na biblioteca: a cópia do job basta
        ce.set_soundtrack(self.job, "clip-01", {"track": "Leve_e_calma.wav", "volume": 30})
        self.assertEqual(self.clip()["presentation"]["soundtrack"]["volume"], 30)
        with self.assertRaises(ValueError):
            ce.set_soundtrack(self.job, "clip-01", {"track": "outra.mp3"})

    def test_desfazer_tira_a_trilha(self):
        snaps = ce.history_record(self.job, ["clip-01"], "trilha")
        ce.set_soundtrack(self.job, "clip-01", {"track": "Leve_e_calma.wav"})
        ce.history_commit(self.job, snaps)
        self.assertTrue(ce.player_props(self.job, "clip-01")["editData"]["soundtrack"]["enabled"])
        ce.history_step(self.job, "clip-01")
        self.assertNotIn("soundtrack", self.clip()["presentation"])
        self.assertFalse((ce.player_props(self.job, "clip-01")["editData"].get("soundtrack") or {}).get("enabled"))

    def test_trilha_antiga_fora_do_painel_continua(self):
        old = {"soundtrack": {"enabled": True, "file": "musica.mp3", "volume": 0.05}}
        self.assertEqual(_merge_manual_visuals({"soundtrack": None}, old)["soundtrack"]["file"], "musica.mp3")
        panel = {"soundtrack": {"enabled": True, "file": "_trabalho/trilhas/a.mp3"}}
        self.assertIsNone(_merge_manual_visuals({"soundtrack": None}, panel)["soundtrack"])

    def test_schema_exige_arquivo_e_volume_valido(self):
        plan = read_json(self.job / "edit-plan.json")
        plan["clips"][0]["presentation"]["soundtrack"] = {"enabled": True, "volume": 200}
        errs = list(Gatekeeper().validator.iter_errors(plan))
        self.assertTrue(errs)
        plan["clips"][0]["presentation"]["soundtrack"] = {"file": "_trabalho/trilhas/a.wav", "offset": 3, "volume": 12}
        self.assertEqual(list(Gatekeeper().validator.iter_errors(plan)), [])


class TestPainelHttp(Base):
    def test_lista_toca_com_range_e_aplica_pelo_painel(self):
        ws = Path(self.tmp.name) / "ws"
        (ws / "remotion").mkdir(parents=True, exist_ok=True)
        server = create_review_server(self.job, workspace=ws, host="127.0.0.1", port=0)
        base = f"http://127.0.0.1:{server.server_address[1]}"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            code, data = panel_tests._http_json(f"{base}/api/soundtracks")
            self.assertEqual(code, 200)
            self.assertEqual([t["id"] for t in data["tracks"]], ["Leve_e_calma.wav"])
            req = urllib.request.Request(f"{base}/soundtracks/Leve_e_calma.wav", headers={"Range": "bytes=0-9"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                self.assertEqual(resp.status, 206)
                self.assertEqual(resp.read(), self.track.read_bytes()[:10])
            code, res = panel_tests._http_json(f"{base}/api/clip/soundtrack", method="POST",
                                               body={"id": "clip-01", "soundtrack": {"track": "Leve_e_calma.wav"}})
            self.assertEqual(code, 200, res)
            self.assertEqual(res["props"]["editData"]["soundtrack"]["file"], "_trabalho/trilhas/Leve_e_calma.wav")
            self.assertEqual(res["history"]["undoLabel"], "trilha")
            with urllib.request.urlopen(f"{base}/_trabalho/trilhas/Leve_e_calma.wav", timeout=10) as resp:
                self.assertEqual(resp.status, 200)
            code, _ = panel_tests._http_json(f"{base}/soundtracks/..%2F..%2Fsegredo.wav")
            self.assertEqual(code, 404)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
