import base64
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
import urllib.request

from clipforge.caption_director import build_stacked_cues, export_shortform_caption_data, extract_output_words_from_clip
from clipforge.gatekeeper import Gatekeeper, editorial_digest
from clipforge.nle_render import render_edl
from clipforge.nle_session import build_shortform_props, prepare_nle_session
from clipforge.pack_transcripts import build_takes_packed, write_takes_packed_for_job
from clipforge.review_panel import create_review_server
from clipforge.runtime import read_json, write_json
from clipforge.speech_regions import detect_silences, snap_range_to_speech, split_ranges_on_silences
from clipforge.studio import save_proxy_manifest
from clipforge.transcriber import ParakeetConfig, ParakeetTranscriber, create_transcriber, is_parakeet_available
from clipforge.verify_cut import verify_cut
from clipforge.voice_levels import audit_ranges_levels
from clipforge.jobpaths import work


def _http_json(url: str, *, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _build_synthetic_speaker_mp4(path: Path) -> Path:
    """Cria um vídeo 30fps de 6s com duas falas claras separadas por silêncio e volumes distintos."""
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=0x1b2436:s=640x360:r=30:d=6",
            "-f", "lavfi", "-i", (
                "aevalsrc="
                "0.35*sin(2*PI*320*t)*between(t\\,0.6\\,2.2)"
                "+0.08*sin(2*PI*240*t)*between(t\\,3.2\\,4.8)"
                ":s=48000:d=6"
            ),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
            str(path),
        ],
        check=True,
    )
    return path


class TestNleAndShortform(unittest.TestCase):
    def test_speech_regions_levels_and_takes_packed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            mp4 = _build_synthetic_speaker_mp4(d / "src.mp4")

            silences = detect_silences(mp4, noise="-32dB", min_silence=0.25)
            self.assertGreaterEqual(len(silences), 2)

            snapped = snap_range_to_speech(mp4, 0.45, 2.38)
            self.assertGreaterEqual(snapped["start"], 0.50)
            self.assertLessEqual(snapped["end"], 2.35)

            # Vale direcionado (micro-pausa <100ms entre duas falas): fim deve ir para a cauda após end-0.06s, sem recuar na sílaba
            tight_mp4 = d / "tight.mp4"
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=0x111111:s=320x180:r=30:d=3",
                    "-f", "lavfi", "-i", (
                        "aevalsrc="
                        "0.30*sin(2*PI*300*t)*between(t\\,0.2\\,1.25)"
                        "+0.30*sin(2*PI*300*t)*between(t\\,1.31\\,1.52)"
                        "+0.30*sin(2*PI*300*t)*between(t\\,1.57\\,2.4)"
                        ":s=48000:d=3"
                    ),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                    str(tight_mp4),
                ],
                check=True,
            )
            snapped_tight = snap_range_to_speech(tight_mp4, 0.22, 1.48)
            self.assertGreaterEqual(snapped_tight["end"], 1.51)
            self.assertLessEqual(snapped_tight["end"], 1.59)

            audit_res = audit_ranges_levels(mp4, [
                {"start": 0.6, "end": 2.2, "beat": "t1"},
                {"start": 3.2, "end": 4.8, "beat": "t2"},
            ], drop_db=5.0)
            audit = audit_res["ranges"]
            self.assertEqual(len(audit), 2)

            split_out = split_ranges_on_silences(mp4, [{"source": "main", "start": 0.5, "end": 4.9, "beat": "tudo"}], min_pause=0.45)
            self.assertEqual(len(split_out), 2)
            self.assertGreater(split_out[1]["start"], split_out[0]["end"] + 0.5)
            self.assertGreater(audit[0]["level_db"], audit[1]["level_db"])
            self.assertTrue(audit[1]["low"])

            transcript = {
                "language": "pt",
                "duration_seconds": 6.0,
                "segments": [
                    {
                        "id": 0, "start": 0.6, "end": 2.2, "source_start": 0.6, "source_end": 2.2,
                        "text": "Primeira fala importante.",
                        "words": [
                            {"word": "Primeira", "start": 0.6, "end": 1.0, "source_start": 0.6, "source_end": 1.0},
                            {"word": "fala", "start": 1.1, "end": 1.5, "source_start": 1.1, "source_end": 1.5},
                            {"word": "importante.", "start": 1.6, "end": 2.2, "source_start": 1.6, "source_end": 2.2},
                        ],
                    },
                    {
                        "id": 1, "start": 3.2, "end": 4.8, "source_start": 3.2, "source_end": 4.8,
                        "text": "Segunda fala baixa.",
                        "words": [
                            {"word": "Segunda", "start": 3.2, "end": 3.6, "source_start": 3.2, "source_end": 3.6},
                            {"word": "fala", "start": 3.7, "end": 4.1, "source_start": 3.7, "source_end": 4.1},
                            {"word": "baixa.", "start": 4.2, "end": 4.8, "source_start": 4.2, "source_end": 4.8},
                        ],
                    },
                ],
            }
            md, takes = build_takes_packed(transcript, video_path=mp4)
            self.assertIn("takes_packed.md", md)
            self.assertIn("BAIXO", md)
            self.assertEqual(len(takes), 2)

            write_json(d / "transcript.json", transcript)
            out_md = write_takes_packed_for_job(d)
            self.assertTrue(out_md.is_file())

    def test_parakeet_transcriber_auto_and_chunked_decode(self) -> None:
        if not is_parakeet_available():
            self.skipTest("modelo Parakeet não instalado nesta máquina")
        auto_tr = create_transcriber("auto")
        self.assertIsInstance(auto_tr, ParakeetTranscriber)

        class _StubResult:
            tokens = [" Olá", " mun", "do."]
            timestamps = [0.6, 1.0, 1.15]

        class _StubStream:
            def __init__(self) -> None:
                self.result = _StubResult()

            def accept_waveform(self, sr: int, samples) -> None:
                self.sr = sr
                self.n = len(samples)

        class _StubRec:
            def create_stream(self):
                return _StubStream()

            def decode_stream(self, stream) -> None:
                return None

        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "speech.wav"
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "aevalsrc=0.25*sin(2*PI*280*t)*between(t\\,0.5\\,2.2):s=16000:d=2.5",
                    "-c:a", "pcm_s16le", str(wav),
                ],
                check=True,
            )
            tr = ParakeetTranscriber(ParakeetConfig(second_listen=False), recognizer_loader=lambda cfg, md: _StubRec())
            res = tr.transcribe(wav)
            self.assertEqual(res.tool_versions.get("asr_backend"), "parakeet-tdt-0.6b-v3-int8")
            self.assertGreaterEqual(len(res.segments), 1)
            self.assertEqual(res.segments[0].text, "Olá mundo.")
            self.assertEqual(" ".join(w.word.strip() for seg in res.segments for w in seg.words), "Olá mundo.")

    def test_nle_jcut_verify_cut_and_caption_director(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            mp4 = _build_synthetic_speaker_mp4(d / "src.mp4")
            edl_path = d / "edl.json"
            out_cut = d / "cut.mp4"
            write_json(edl_path, {
                "fps": 30,
                "sources": {"main": str(mp4)},
                "grade": "none",
                "ranges": [
                    {"source": "main", "start": 0.6, "end": 2.2, "beat": "t1"},
                    {"source": "main", "start": 3.2, "end": 4.8, "beat": "t2"},
                ],
            })
            res = render_edl(edl_path, out_cut, preview=True, jobs=2)
            self.assertTrue(out_cut.is_file())
            self.assertTrue(res["jcut_active"])
            edl = read_json(edl_path)
            self.assertEqual(len(edl["jcut_timeline"]), 2)

            qc = verify_cut(edl_path, out_cut)
            self.assertTrue(qc["duration_ok"], f"Duração inesperada: {qc}")
            self.assertEqual(qc["black"], [])
            self.assertEqual(qc["range_levels"][1]["verdict"], "LOW-LEVEL")

            transcript = {
                "segments": [
                    {
                        "id": 10, "source_start": 0.6, "source_end": 2.2,
                        "words": [
                            {"word": "Isso", "source_start": 0.65, "source_end": 0.95},
                            {"word": "nunca", "source_start": 1.0, "source_end": 1.45},
                            {"word": "falha.", "source_start": 1.5, "source_end": 2.1},
                        ],
                    },
                    {
                        "id": 11, "source_start": 3.2, "source_end": 4.8,
                        "words": [
                            {"word": "Confie", "source_start": 3.25, "source_end": 3.8},
                            {"word": "sempre.", "source_start": 3.9, "source_end": 4.65},
                        ],
                    },
                ],
            }
            emphasis = [{"segmentId": 10, "wordIndex": 1, "word": "nunca", "sourceStart": 1.0, "role": "negation"}]
            words = extract_output_words_from_clip(transcript, edl, emphasis_words=emphasis)
            self.assertEqual(len(words), 5)
            nunca_w = next(w for w in words if w["text"] == "nunca")
            self.assertTrue(nunca_w.get("emphasized"))
            self.assertEqual(nunca_w.get("emphRole"), "negation")
            confie_w = next(w for w in words if w["text"] == "Confie")
            self.assertLess(confie_w["startMs"], 1900)

            cues = build_stacked_cues(words)
            self.assertTrue(any(any(c.get("lineEmph")) or c["preset"] == "SOLO_OUTLINE" for c in cues))
            caps_p, cues_p = export_shortform_caption_data(transcript, edl, d, emphasis_words=emphasis)
            self.assertTrue(caps_p.is_file() and cues_p.is_file())

    def test_nle_panel_rebrand_live_overlay_split_and_style(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = Path(__file__).resolve().parent.parent
            job = root / "job"
            proxies = work(job, "proxies")
            proxies.mkdir(parents=True, exist_ok=True)
            src = _build_synthetic_speaker_mp4(root / "source.mp4")

            write_json(job / "transcript.json", {
                "language": "pt",
                "duration_seconds": 6.0,
                "segments": [
                    {
                        "id": 0, "start": 0.6, "end": 4.8, "source_start": 0.6, "source_end": 4.8,
                        "text": "Eu não desisto jamais.",
                        "words": [
                            {"word": "Eu", "source_start": 0.65, "source_end": 0.9},
                            {"word": "não", "source_start": 0.95, "source_end": 1.3},
                            {"word": "desisto", "source_start": 1.35, "source_end": 1.9},
                            {"word": "jamais.", "source_start": 3.3, "source_end": 4.4},
                        ],
                    }
                ],
            })
            save_proxy_manifest(job, [{
                "clip_id": "clip-01",
                "proxy_filename": "clip-01-proxy.mp4",
                "relative_url": "proxies/clip-01-proxy.mp4",
                "headroom_start": 0.0,
                "headroom_end": 6.0,
            }])
            (proxies / "clip-01-proxy.mp4").write_bytes(src.read_bytes())

            plan = {
                "schema_version": "2.1",
                "project_id": "nle-test",
                "source": {"path": str(src), "duration_seconds": 6.0},
                "duration_policy": {"mode": "natural", "min_seconds": 1, "max_seconds": 90, "preferred_seconds": 15},
                "clips": [{
                    "id": "clip-01",
                    "version": 1,
                    "editorial_version": 1,
                    "title": "Corte Piloto",
                    "hook": "Eu não desisto",
                    "central_idea": "Foco",
                    "development": "Segue",
                    "ending": "Fim",
                    "editorial_reason": "Teste",
                    "evidence": [],
                    "source_start_seconds": 0.6,
                    "source_end_seconds": 4.8,
                    "duration_seconds": 4.2,
                    "curation_status": "passed",
                    "human_decision": "pending",
                    "render_status": "not_started",
                    "reviews": [],
                    "presentation": {
                        "openingHook": {"model": "podcast", "lines": ["NÃO DESISTA"]},
                        "staticCameraX": 320.0,
                        "captionPreset": "stacked",
                        "emphasisWords": [{"segmentId": 0, "wordIndex": 1, "word": "não", "sourceStart": 0.95, "role": "negation"}],
                    },
                }],
            }
            plan["clips"][0]["human_editorial_approval"] = {
                "version": 1,
                "editorial_sha256": editorial_digest(plan, plan["clips"][0]),
                "notes": "ok",
            }
            Gatekeeper().validator.validate(plan)
            write_json(job / "edit-plan.json", plan)

            prepare_nle_session(job, "clip-01", snap=False, preview=True)

            server = create_review_server(job, workspace=ws, host="127.0.0.1", port=0)
            base = f"http://127.0.0.1:{server.server_address[1]}"
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with urllib.request.urlopen(f"{base}/legacy") as resp:
                    html = resp.read().decode("utf-8")
                    self.assertIn("ClipForge Studio", html)
                    self.assertNotIn("edvid", html.lower())
                    self.assertIn("previewOverlay", html)
                    self.assertIn("btnRenderFase2", html)

                with urllib.request.urlopen(f"{base}/assets/clipforge-logo.svg") as logo_r:
                    self.assertEqual(logo_r.status, 200)
                    self.assertIn(b"CLIP", logo_r.read())

                _, wave = _http_json(f"{base}/gen/waveform.json")
                self.assertGreater(wave.get("peaksPerSec", 0), 0)
                self.assertGreater(len(wave.get("max", [])), 50)

                _, man = _http_json(f"{base}/gen/thumbs/meta.json")
                self.assertGreaterEqual(man["count"], 1)
                with urllib.request.urlopen(f"{base}/gen/thumbs/0001.jpg") as thumb_r:
                    self.assertEqual(thumb_r.status, 200)
                    self.assertTrue(thumb_r.read().startswith(b"\xff\xd8"))

                code, applied = _http_json(f"{base}/api/apply-nle", method="POST", body={
                    "clip_id": "clip-01",
                    "snap": False,
                    "edl": {
                        "ranges": [
                            {"source": "main", "start": 0.6, "end": 2.1, "beat": "a"},
                            {"source": "main", "start": 3.2, "end": 4.7, "beat": "b"},
                        ],
                    },
                    "notes": [{"start": 1.4, "end": 1.6, "text": "manter firme"}],
                })
                self.assertEqual(code, 200)
                self.assertTrue(applied["ok"])
                self.assertEqual(applied["version"], 2)

                updated_plan = read_json(job / "edit-plan.json")
                self.assertEqual(len(updated_plan["clips"][0]["presentation"]["sourceIntervals"]), 2)

                code, st_res = _http_json(f"{base}/api/apply-style", method="POST", body={
                    "clip_id": "clip-01",
                    "edit": "split",
                    "headline": "card",
                    "captions": "karaoke",
                    "accent": "#09b5b7",
                    "elements": {"zoomAuto": True, "zoomCuts": True, "flashCut": True, "tracking": False, "musicAI": False},
                    "note": "Teste Fase 2",
                })
                self.assertEqual(code, 200)
                self.assertTrue(st_res["ok"])
                updated_plan2 = read_json(job / "edit-plan.json")
                self.assertEqual(updated_plan2["clips"][0]["presentation"]["captionPreset"], "karaoke-rise")
                self.assertEqual(updated_plan2["clips"][0]["presentation"]["shortformStyle"]["edit"], "split")

                # Simula MP4 renderizado e verifica invalidação automática ao editar / escolher estilo
                renders_dir = work(job, "renders-tecnico")
                renders_dir.mkdir(parents=True, exist_ok=True)
                (renders_dir / "clip-01-shortform-vertical.mp4").write_bytes(b"ftypmp42" * 200)
                st_file = work(job, "preview") / "clip-01" / "state.json"
                st_data = json.loads(st_file.read_text(encoding="utf-8"))
                st_data["finalVideo"] = "../final/clip-01.mp4"
                st_data["finalStale"] = False
                st_file.write_text(json.dumps(st_data), encoding="utf-8")

                _, state_with_final = _http_json(f"{base}/api/state")
                self.assertIn("finalVideo", state_with_final["mtimes"])
                self.assertTrue(state_with_final["clips"][0]["final_video_available"])

                # Novo ajuste de estilo invalida MP4 anterior (mantém Prévia Ao Vivo)
                _http_json(f"{base}/api/apply-style", method="POST", body={
                    "clip_id": "clip-01",
                    "edit": "limpa",
                    "headline": "outline",
                    "captions": "stacked",
                    "accent": "#ff7713",
                    "elements": {"zoomAuto": True, "zoomCuts": True, "flashCut": False, "tracking": False, "musicAI": False},
                })
                _, state_after_edit = _http_json(f"{base}/api/state")
                self.assertNotIn("finalVideo", state_after_edit["mtimes"])
                self.assertFalse(state_after_edit["clips"][0]["final_video_available"])

                # Divisão automática opcional em pausas internas
                code, split_res = _http_json(f"{base}/api/auto-split", method="POST", body={
                    "clip_id": "clip-01",
                    "min_pause": 0.45,
                    "apply": False,
                })
                self.assertEqual(code, 200)
                self.assertTrue(split_res["ok"])
                self.assertGreaterEqual(len(split_res["ranges"]), 2)

                # Adição de Insert B-roll (PNG) + Palavra Atrás da Pessoa + preservação após troca de estilo + staging em build_shortform_props
                tiny_png_b64 = base64.b64encode(
                    base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=")
                ).decode("ascii")
                code, ins_res = _http_json(f"{base}/api/add-visual-asset", method="POST", body={
                    "clip_id": "clip-01",
                    "kind": "insert",
                    "start": 0.5,
                    "dur": 1.2,
                    "label": "B-roll gráfico",
                    "filename": "broll.png",
                    "data_base64": f"data:image/png;base64,{tiny_png_b64}",
                })
                self.assertEqual(code, 200)
                self.assertTrue(ins_res["ok"])
                ins_ref = ins_res["ref"]

                code, beh_res = _http_json(f"{base}/api/add-visual-asset", method="POST", body={
                    "clip_id": "clip-01",
                    "kind": "behind_word",
                    "start": 1.1,
                    "dur": 1.0,
                    "words": ["FOCO"],
                })
                self.assertEqual(code, 200)
                self.assertTrue(beh_res["ok"])

                _http_json(f"{base}/api/apply-style", method="POST", body={
                    "clip_id": "clip-01",
                    "edit": "limpa",
                    "headline": "outline",
                    "captions": "karaoke",
                    "accent": "#09b5b7",
                    "elements": {"zoomAuto": True, "zoomCuts": True, "flashCut": False, "tracking": False, "musicAI": False},
                })
                ed_saved = json.loads((work(job, "preview") / "clip-01" / "edit-data.json").read_text(encoding="utf-8"))
                self.assertTrue(any(x.get("ref") == ins_ref for x in ed_saved.get("inserts", [])))
                self.assertTrue(any(x.get("words") == ["FOCO"] for x in ed_saved.get("behind", [])))

                staged_pub = ws / "public"
                props = build_shortform_props(job, read_json(job / "edit-plan.json")["clips"][0], {}, public_dir=staged_pub)
                staged_src = props["editData"]["inserts"][-1]["src"]
                self.assertTrue((staged_pub / staged_src).is_file())

                _http_json(f"{base}/api/remove-visual-asset", method="POST", body={"clip_id": "clip-01", "ref": ins_ref})
                ed_after_rm = json.loads((work(job, "preview") / "clip-01" / "edit-data.json").read_text(encoding="utf-8"))
                self.assertFalse(any(x.get("ref") == ins_ref for x in ed_after_rm.get("inserts", [])))

                # Aprovação explícita via UI passa no Gatekeeper completo
                code, app_res = _http_json(f"{base}/api/approve-clip", method="POST", body={"clip_id": "clip-01"})
                self.assertEqual(code, 200)
                self.assertEqual(app_res["human_decision"], "approved")
                final_plan = read_json(job / "edit-plan.json")
                gate_res = Gatekeeper().verify_clip(final_plan, "clip-01", base_dir=job)
                self.assertTrue(gate_res.authorized, f"Gatekeeper bloqueou corte aprovado: {gate_res.reasons}")
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
