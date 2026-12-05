import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from clipforge.contact_sheet import compose_contact_sheet_grid, plan_contact_sheet_frames
from clipforge.evidence import apply_adjustments
from clipforge.gatekeeper import Gatekeeper, editorial_digest
from clipforge.review_panel import ReviewPanelService, create_review_server
from clipforge.runtime import read_json, write_json
from clipforge.studio import save_proxy_manifest
from clipforge.jobpaths import work


WORKSPACE_ROOT = Path(__file__).resolve().parent.parent


def _http_json(url: str, *, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


class TestContactSheetsB1(unittest.TestCase):
    def test_plan_frames_includes_cover_hook_emphasis_treatment_and_framing_pairs(self) -> None:
        clip = {
            "id": "clip-01",
            "version": 1,
            "source_start_seconds": 100.0,
            "source_end_seconds": 115.0,
            "presentation": {
                "openingHook": {"model": "podcast", "lines": ["A VIRADA"]},
                "coverFrame": 12,
                "captionPreset": "stacked",
                "emphasisWords": [
                    {"segmentId": 1, "wordIndex": 2, "word": "agora", "sourceStart": 105.0, "role": "core"}
                ],
                "editStyle": {
                    "style": "virada",
                    "cues": [{"startFrame": 180, "endFrame": 240, "text": "Ponto de virada"}],
                },
                "scenes": [
                    {"startFrame": 0, "endFrame": 210, "cameraX": 400},
                    {"startFrame": 210, "endFrame": 450, "cameraX": 1400},
                ],
            },
        }
        framing_segments = [
            {"startFrame": 0, "endFrame": 300, "sourceShotType": "guest_closeup", "activeSpeaker": "guest", "cameraX": 835},
            {"startFrame": 300, "endFrame": 450, "sourceShotType": "wide_two_shot", "activeSpeaker": "host", "topCameraX": 1520},
        ]
        cards = plan_contact_sheet_frames(clip, framing_segments=framing_segments)
        roles = [c["role"] for c in cards]
        self.assertIn("cover", roles)
        self.assertIn("hook", roles)
        self.assertIn("emphasis", roles)
        self.assertIn("treatment", roles)
        self.assertEqual(roles.count("framing_before"), 2)
        self.assertEqual(roles.count("framing_after"), 2)
        # Confere os frames imediatamente antes (208/298) e depois (212/302) das trocas
        before_frames = {c["frame"] for c in cards if c["role"] == "framing_before"}
        after_frames = {c["frame"] for c in cards if c["role"] == "framing_after"}
        self.assertEqual(before_frames, {208, 298})
        self.assertEqual(after_frames, {212, 302})

    def test_compose_contact_sheet_grid_builds_png(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            cards = []
            for idx, label in enumerate(("CAPA · coverFrame 10", "HOOK PODCAST", "ÊNFASE 'não'", "ESTILO VIRADA")):
                img = d / f"tile{idx}.png"
                subprocess.run([
                    "ffmpeg", "-v", "error", "-y", "-f", "lavfi",
                    "-i", f"color=c=0x{20 + idx * 10:02x}3045:s=360x640", "-frames:v", "1", str(img),
                ], check=True)
                cards.append({
                    "title": label,
                    "detail": f"frame {idx * 30}",
                    "image_path": str(img),
                })
            out_png = d / "sheet.png"
            compose_contact_sheet_grid(
                cards,
                out_png,
                header_title="clip-01 · v1 · Teste",
                workspace=WORKSPACE_ROOT,
                columns=2,
            )
            self.assertTrue(out_png.is_file())
            self.assertGreater(out_png.stat().st_size, 5000)


class TestReviewPanelB2(unittest.TestCase):
    def _build_fixture_job(self, root: Path) -> Path:
        job = root / "job"
        proxies = work(job, "proxies")
        proxies.mkdir(parents=True, exist_ok=True)
        src = root / "source.mp4"
        src.write_bytes(b"video-src")
        proxy_bytes = b"0123456789" * 20
        proxy_file = proxies / "clip-01-proxy.mp4"
        proxy_file.write_bytes(proxy_bytes)
        save_proxy_manifest(job, [{
            "clip_id": "clip-01",
            "proxy_filename": "clip-01-proxy.mp4",
            "relative_url": "proxies/clip-01-proxy.mp4",
            "headroom_start": 5.0,
            "headroom_end": 25.0,
        }])
        write_json(job / "transcript.json", {
            "language": "pt",
            "duration_seconds": 60.0,
            "segments": [{
                "id": 0,
                "start": 10.0,
                "end": 18.0,
                "source_start": 10.0,
                "source_end": 18.0,
                "text": "Eu não desisto.",
                "words": [
                    {"word": "Eu", "start": 10.0, "end": 10.3, "source_start": 10.0, "source_end": 10.3},
                    {"word": "não", "start": 10.4, "end": 10.8, "source_start": 10.4, "source_end": 10.8},
                    {"word": "desisto.", "start": 10.9, "end": 11.6, "source_start": 10.9, "source_end": 11.6},
                ],
            }],
        })
        plan = {
            "schema_version": "2.1",
            "project_id": "panel-test",
            "source": {"path": str(src), "duration_seconds": 60.0},
            "duration_policy": {"mode": "natural", "min_seconds": 5, "max_seconds": 90, "preferred_seconds": 30},
            "clips": [{
                "id": "clip-01",
                "version": 1,
                "editorial_version": 1,
                "title": "Persistência",
                "hook": "Eu não desisto.",
                "central_idea": "Foco",
                "development": "Segue firme",
                "ending": "Fim",
                "editorial_reason": "Teste",
                "evidence": [],
                "source_start_seconds": 10.0,
                "source_end_seconds": 18.0,
                "duration_seconds": 8.0,
                "curation_status": "passed",
                "human_decision": "pending",
                "render_status": "not_started",
                "reviews": [],
                "presentation": {
                    "openingHook": {"model": "podcast", "lines": ["NÃO DESISTA"]},
                    "staticCameraX": 960.0,
                    "captionPreset": "widescreen-clean",
                    "showSubtitles": True,
                    "subtitleFontSize": 28,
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
        return job

    def test_http_panel_states_range_streaming_and_stale_version_reconciliation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            (ws / "remotion").mkdir(parents=True, exist_ok=True)
            job = self._build_fixture_job(root)

            server = create_review_server(job, workspace=ws, host="127.0.0.1", port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{port}"
            try:
                # 1. Página inicial e estado inicial
                with urllib.request.urlopen(f"{base}/legacy") as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode("utf-8")
                    self.assertIn("ClipForge Studio", html)

                code, st = _http_json(f"{base}/api/state")
                self.assertEqual(code, 200)
                self.assertEqual(len(st["clips"]), 1)
                self.assertEqual(len(st["clips"][0]["transcript_words"]), 3)
                self.assertFalse(st["clips"][0]["review_status"]["saved"])
                self.assertFalse(st["clips"][0]["review_status"]["applied"])

                # 2. Range request 206 no proxy já gerado pelo Studio
                range_req = urllib.request.Request(f"{base}/media/clip-01", headers={"Range": "bytes=0-15"})
                with urllib.request.urlopen(range_req) as r_resp:
                    self.assertEqual(r_resp.status, 206)
                    self.assertEqual(r_resp.read(), b"0123456789012345")

                # 3. Salvar nota/rascunho -> estado Salvo
                new_pres = {
                    **st["clips"][0]["presentation"],
                    "captionPreset": "stacked",
                    "emphasisWords": [{"segmentId": 0, "wordIndex": 1, "word": "não", "sourceStart": 10.4, "role": "negation"}],
                }
                code, d_res = _http_json(f"{base}/api/draft", method="POST", body={
                    "clipId": "clip-01",
                    "baseVersion": 1,
                    "interval": [10.2, 12.0],
                    "note": "Testar stacked destacando não",
                    "presentation": new_pres,
                })
                self.assertEqual(code, 200)
                self.assertEqual(d_res["status"], "saved")
                _, st2 = _http_json(f"{base}/api/state")
                self.assertTrue(st2["clips"][0]["review_status"]["saved"])
                self.assertFalse(st2["clips"][0]["review_status"]["applied"])

                # 4. Aplicar no plano -> gera nova versão v2 (estado Aplicado, prévia ainda desatualizada)
                code, a_res = _http_json(f"{base}/api/apply", method="POST", body={
                    "clipId": "clip-01",
                    "expectedVersion": 1,
                    "interval": [10.2, 12.0],
                    "note": "Aplicar stacked v2",
                    "presentation": new_pres,
                })
                self.assertEqual(code, 200)
                self.assertEqual(a_res["version"], 2)
                _, st3 = _http_json(f"{base}/api/state")
                self.assertTrue(st3["clips"][0]["review_status"]["applied"])
                self.assertFalse(st3["clips"][0]["review_status"]["preview_updated"])

                # 5. Atualizar prévia -> estado Prévia Atualizada
                code, p_res = _http_json(f"{base}/api/refresh-preview", method="POST", body={
                    "clipId": "clip-01",
                    "renderSheet": False,
                })
                self.assertEqual(code, 200)
                self.assertEqual(p_res["status"], "preview_updated")
                _, st4 = _http_json(f"{base}/api/state")
                self.assertTrue(st4["clips"][0]["review_status"]["preview_updated"])

                # 6. Simula aba aberta na v2 enquanto plano avança para v3 fora do painel -> exige reconciliação sem perder a nota
                ext_req = root / "ext_req.json"
                write_json(ext_req, [{
                    "id": "clip-01",
                    "expected_version": 2,
                    "presentation": {**new_pres, "captionPreset": "scatter"},
                }])
                apply_adjustments(job / "edit-plan.json", job / "transcript.json", ext_req)

                stale_pres = {**new_pres, "captionPreset": "karaoke-rise"}
                code, conflict = _http_json(f"{base}/api/apply", method="POST", body={
                    "clipId": "clip-01",
                    "expectedVersion": 2,
                    "interval": [10.5, 13.5],
                    "note": "Trocar para karaoke sem perder esta nota!",
                    "presentation": stale_pres,
                })
                self.assertEqual(code, 409)
                self.assertEqual(conflict["status"], "reconciliation_required")
                self.assertEqual(conflict["current_version"], 3)
                self.assertEqual(conflict["preserved_note"], "Trocar para karaoke sem perder esta nota!")

                notes_saved = read_json(job / "review-notes.json")["clips"]["clip-01"]["reconciliation_pending"]
                self.assertEqual(notes_saved["note"], "Trocar para karaoke sem perder esta nota!")
                self.assertEqual(notes_saved["interval"], [10.5, 13.5])

                # Reconciliando explicitamente com v3 -> aplica para v4
                code, rec_ok = _http_json(f"{base}/api/apply", method="POST", body={
                    "clipId": "clip-01",
                    "expectedVersion": 3,
                    "interval": [10.5, 13.5],
                    "note": "Reconciliado para v3",
                    "presentation": stale_pres,
                })
                self.assertEqual(code, 200)
                self.assertEqual(rec_ok["version"], 4)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
