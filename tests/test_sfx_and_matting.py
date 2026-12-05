import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import urllib.request
from unittest.mock import patch

import numpy as np

from clipforge.evidence import apply_adjustments, compute_emphasis_metrics
from clipforge.finishing import (
    assemble_master_audio,
    build_timeline_map,
    classify_color_profile,
    measure_av_sync,
    remap_subtitles_for_timeline,
    social_sdr_color_filter,
    verify_sdr_color_output,
)
from clipforge.gatekeeper import Gatekeeper, calculate_approval_snapshot
from clipforge.matting import (
    compute_matte_cache_key,
    evaluate_matte_frames,
    generate_matting_for_clip,
    resolve_rvm_model_path,
    select_matting_windows,
)
from clipforge.production import build_spec, vertical_props
from clipforge.review_panel import ReviewPanelService, create_review_server
from clipforge.runtime import read_json, write_json
from clipforge.sfx import generate_sfx_stem, is_sfx_enabled_for_clip, measure_sfx_sync
from clipforge.studio import save_proxy_manifest
from clipforge.jobpaths import work


WORKSPACE_ROOT = Path(__file__).resolve().parent.parent


def _make_speech_and_person_mp4(path: Path, *, duration: float = 3.5, fps: int = 30) -> None:
    """Cria MP4 H.264/AAC sintético com silhueta móvel + locução modulada conhecida."""
    n = max(1, int(round(duration * fps)))
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi",
            "-i", (
                f"color=c=#182438:s=640x360:r={fps}:d={duration},"
                f"drawbox=x='180+40*sin(2*t)':y=80:w=220:h=260:color=#eab380:t=fill"
            ),
            "-f", "lavfi",
            "-i", (
                f"aevalsrc='0.14*(0.6+0.4*sin(2*PI*3*t))*sin(2*PI*220*t)*gt(mod(t,1.2),0.15)':"
                f"s=48000:d={duration}"
            ),
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            "-t", f"{duration:.3f}",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    _ = n


class TestSfxC1(unittest.TestCase):
    def test_sober_profile_and_v20_compat_start_with_no_sfx(self) -> None:
        v20_plan = {"schema_version": "2.0", "clips": []}
        v20_clip = {
            "id": "clip-01",
            "presentation": {
                "editStyle": {"style": "virada", "cues": [{"startFrame": 10, "endFrame": 40, "text": "A"}]}
            },
        }
        enabled_20, reason_20 = is_sfx_enabled_for_clip(v20_plan, v20_clip)
        self.assertFalse(enabled_20)
        self.assertEqual(reason_20, "schema_2.0_backward_compat")

        v22_plan = {"schema_version": "2.2", "clips": []}
        sober_clip = {
            "id": "clip-02",
            "presentation": {
                "captionPreset": "widescreen-clean",
                "editStyle": {"style": "relato", "cues": [{"startFrame": 10, "endFrame": 45, "text": "Calma"}]},
            },
        }
        enabled_sober, _ = is_sfx_enabled_for_clip(v22_plan, sober_clip)
        self.assertFalse(enabled_sober)

    def test_dynamic_sfx_syncs_to_event_frame_and_calibrates_below_voice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src.mp4"
            _make_speech_and_person_mp4(src, duration=4.0)
            plan = {
                "schema_version": "2.2",
                "project_id": "sfx-test",
                "source": {"path": str(src), "duration_seconds": 4.0, "width": 640, "height": 360, "fps": 30},
                "duration_policy": {"mode": "natural", "min_seconds": 2, "max_seconds": 60, "preferred_seconds": 10},
                "clips": [
                    {
                        "id": "clip-01",
                        "version": 1,
                        "title": "Teste SFX",
                        "hook": "Hook",
                        "central_idea": "Ideia",
                        "development": "Dev",
                        "ending": "Fim",
                        "evidence": [{"start_seconds": 0.0, "end_seconds": 3.5, "quote": "Foco agora."}],
                        "source_start_seconds": 0.0,
                        "source_end_seconds": 3.5,
                        "duration_seconds": 3.5,
                        "curation_status": "passed",
                        "human_decision": "pending",
                        "render_status": "not_started",
                        "reviews": [],
                        "presentation": {
                            "openingHook": {"model": "podcast", "lines": ["TESTE"]},
                            "staticCameraX": 320.0,
                            "captionPreset": "stacked",
                            "sfxEnabled": True,
                            "editStyle": {
                                "style": "evidencia",
                                "cues": [{"startFrame": 30, "endFrame": 60, "text": "FATO"}],
                            },
                            "emphasisWords": [
                                {"segmentId": 1, "wordIndex": 0, "word": "agora", "sourceStart": 2.0, "role": "core", "sfx": True, "sfxRole": "pop"}
                            ],
                        },
                    }
                ],
            }
            write_json(root / "edit-plan.json", plan)
            rep = generate_sfx_stem(root, "clip-01")
            self.assertTrue(rep["enabled"])
            self.assertEqual(len(rep["events"]), 2)
            self.assertLessEqual(rep["stem_peak_dbfs"], -6.0)
            wav_file = work(root, "sfx") / "clip-01.wav"
            self.assertTrue(wav_file.is_file())

            sync = measure_sfx_sync(wav_file, work(root, "sfx") / "clip-01.sfx.json", tolerance_ms=25.0)
            self.assertTrue(sync["passed"], f"Sync fora da tolerância: {sync}")
            self.assertLessEqual(sync["max_abs_offset_ms"], 15.0)

            # Verifica que ReviewPanel serve exatamente o mesmo stem wav
            save_proxy_manifest(root, [{"clip_id": "clip-01", "proxy_filename": "clip-01-proxy.mp4"}])
            (work(root, "proxies")).mkdir(parents=True, exist_ok=True)
            (work(root, "proxies") / "clip-01-proxy.mp4").write_bytes(src.read_bytes())
            write_json(root / "transcript.json", {
                "language": "pt",
                "duration_seconds": 4.0,
                "segments": [{
                    "id": 1, "start": 0.5, "end": 2.8, "source_start": 0.5, "source_end": 2.8,
                    "text": "agora sim",
                    "words": [
                        {"word": "agora", "start": 2.0, "end": 2.4, "source_start": 2.0, "source_end": 2.4},
                        {"word": "sim", "start": 2.4, "end": 2.8, "source_start": 2.4, "source_end": 2.8},
                    ],
                }],
            })
            server = create_review_server(root, workspace=WORKSPACE_ROOT, host="127.0.0.1", port=0)
            port = server.server_address[1]
            import threading
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/sfx/clip-01", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.read(), wav_file.read_bytes())
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as resp:
                    st = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(st["clips"][0]["sfx_url"], "/sfx/clip-01")
            finally:
                server.shutdown()
                server.server_close()


class TestMattingC2(unittest.TestCase):
    def test_select_windows_only_marked_and_skips_cutaway(self) -> None:
        plan = {"schema_version": "2.2"}
        clip = {
            "id": "clip-01",
            "source_start_seconds": 10.0,
            "source_end_seconds": 25.0,
            "presentation": {
                "staticCameraX": 835.0,
                "editStyle": {
                    "style": "virada",
                    "cues": [
                        {"startFrame": 30, "endFrame": 60, "text": "Atrás sim", "behindPerson": True},
                        {"startFrame": 90, "endFrame": 120, "text": "Normal", "behindPerson": False},
                        {"startFrame": 150, "endFrame": 180, "text": "Cutaway", "behindPerson": True, "cutawayFrame": 12},
                    ],
                },
            },
        }
        wins = select_matting_windows(plan, clip)
        self.assertEqual(len(wins), 1)
        self.assertEqual(wins[0]["cue_index"], 0)
        self.assertEqual((wins[0]["start_frame"], wins[0]["end_frame"]), (30, 60))

    def test_evaluate_matte_catches_empty_flood_and_person_swap_and_exempts_cuts(self) -> None:
        h, w = 64, 64
        good = []
        for i in range(6):
            a = np.zeros((h, w), dtype=np.float32)
            a[10:50, 20 + i : 44 + i] = 1.0
            good.append(a)
        self.assertTrue(evaluate_matte_frames(good)["passed"])

        empty = [np.zeros((h, w), dtype=np.float32) for _ in range(3)]
        self.assertIn("foreground_empty", evaluate_matte_frames(empty)["failure_reasons"])

        flood = [np.ones((h, w), dtype=np.float32) for _ in range(3)]
        self.assertIn("foreground_flooded", evaluate_matte_frames(flood)["failure_reasons"])

        # Troca brusca de pessoa no frame 3 sem corte registrado
        swap = [np.zeros((h, w), dtype=np.float32) for _ in range(6)]
        for i in range(3):
            swap[i][10:50, 4:24] = 1.0
        for i in range(3, 6):
            swap[i][10:50, 40:60] = 1.0
        bad_swap = evaluate_matte_frames(swap)
        self.assertFalse(bad_swap["passed"])
        self.assertIn("temporal_instability_or_person_swap", bad_swap["failure_reasons"])
        # Quando o corte está registrado nas cenas no índice 3, a descontinuidade é permitida
        self.assertTrue(evaluate_matte_frames(swap, camera_cut_indices={3})["passed"])

    def test_cache_reuse_invalidation_and_fallback_when_missing_or_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src.mp4"
            _make_speech_and_person_mp4(src, duration=2.5)
            plan = {
                "schema_version": "2.2",
                "project_id": "matte-test",
                "source": {"path": str(src), "duration_seconds": 2.5, "sha256": "a" * 64},
                "duration_policy": {"mode": "natural", "min_seconds": 1, "max_seconds": 60, "preferred_seconds": 10},
                "clips": [
                    {
                        "id": "clip-01",
                        "version": 1,
                        "title": "Teste C2",
                        "hook": "H",
                        "central_idea": "I",
                        "development": "D",
                        "ending": "E",
                        "evidence": [{"start_seconds": 0.0, "end_seconds": 2.0, "quote": "Ok"}],
                        "source_start_seconds": 0.0,
                        "source_end_seconds": 2.0,
                        "duration_seconds": 2.0,
                        "curation_status": "passed",
                        "human_decision": "pending",
                        "render_status": "not_started",
                        "reviews": [],
                        "presentation": {
                            "openingHook": {"model": "podcast", "lines": ["OK"]},
                            "staticCameraX": 320.0,
                            "editStyle": {
                                "style": "virada",
                                "cues": [{"startFrame": 10, "endFrame": 22, "text": "VIRADA", "behindPerson": True}],
                            },
                        },
                    }
                ],
            }
            write_json(root / "edit-plan.json", plan)

            # Sem modelo => fallback elegante para variante simples
            with patch("clipforge.matting.resolve_rvm_model_path", return_value=None):
                fb = generate_matting_for_clip(root, "clip-01", workspace=root)
                self.assertEqual(len(fb["overlays"]), 1)
                self.assertTrue(fb["overlays"][0]["fallback"])
                self.assertEqual(fb["overlays"][0]["reason"], "rvm_model_missing")

            # Com modelo local real: 1ª chamada gera e 2ª reutiliza cache enquanto (fonte, intervalo, enquadramento) batem
            real_model = resolve_rvm_model_path(WORKSPACE_ROOT)
            if real_model is not None:
                # Limpa sidecar de fallback para executar com o modelo real
                for p in (root / "mattes").glob("*.matte.json"):
                    p.unlink()
                r1 = generate_matting_for_clip(root, "clip-01", workspace=WORKSPACE_ROOT, model_path=real_model)
                r2 = generate_matting_for_clip(root, "clip-01", workspace=WORKSPACE_ROOT, model_path=real_model)
                self.assertFalse(r1["overlays"][0]["reused"])
                self.assertTrue(r2["overlays"][0]["reused"])
                self.assertEqual(r1["overlays"][0]["cacheKey"], r2["overlays"][0]["cacheKey"])

                # Alterar enquadramento invalida o cache e recalcula
                plan["clips"][0]["presentation"]["staticCameraX"] = 480.0
                write_json(root / "edit-plan.json", plan)
                r3 = generate_matting_for_clip(root, "clip-01", workspace=WORKSPACE_ROOT, model_path=real_model)
                self.assertFalse(r3["overlays"][0]["reused"])
                self.assertNotEqual(r1["overlays"][0]["cacheKey"], r3["overlays"][0]["cacheKey"])


class TestBackwardCompatAndPilotAcceptance(unittest.TestCase):
    def test_v20_approved_plan_stays_valid_and_emphasis_audit_tracks_curator_choices(self) -> None:
        base_em = [
            {"segmentId": 1, "wordIndex": 0, "word": "nunca", "sourceStart": 10.1, "role": "negation"},
            {"segmentId": 1, "wordIndex": 3, "word": "chave", "sourceStart": 10.6, "role": "core"},
            {"segmentId": 2, "wordIndex": 1, "word": "hoje", "sourceStart": 11.4, "role": "accent"},
        ]
        final_em = [
            {"segmentId": 1, "wordIndex": 0, "word": "nunca", "sourceStart": 10.1, "role": "negation"},  # mantida
            {"segmentId": 1, "wordIndex": 4, "word": "porta", "sourceStart": 10.9, "role": "core"},      # trocada
            {"segmentId": 2, "wordIndex": 5, "word": "extra", "sourceStart": 12.1, "role": "contrast"},  # adicionada (sobreposto/removido)
        ]
        metrics = compute_emphasis_metrics(base_em, final_em)
        self.assertEqual(metrics["kept"], 1)
        self.assertEqual(metrics["swapped"], 2)  # chave->porta e hoje->extra no pareamento
        self.assertEqual(metrics["removed"], 0)

        only_removed = compute_emphasis_metrics(base_em, base_em[:1])
        self.assertEqual((only_removed["kept"], only_removed["swapped"], only_removed["removed"]), (1, 0, 2))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            v20_plan_path = root / "edit-plan.json"
            spec_out = root / "spec.json"
            v20_plan = {
                "schema_version": "2.0",
                "project_id": "legacy-v20",
                "source": {"path": "src.mp4", "duration_seconds": 30.0},
                "duration_policy": {"mode": "natural", "min_seconds": 5, "max_seconds": 60, "preferred_seconds": 15},
                "clips": [
                    {
                        "id": "clip-legacy",
                        "version": 2,
                        "title": "Legado aprovado",
                        "hook": "Hook legado",
                        "central_idea": "Ideia",
                        "development": "Dev",
                        "ending": "Fim",
                        "editorial_reason": "Compatibilidade legada v2.0",
                        "evidence": [{"start_seconds": 1.0, "end_seconds": 10.0, "quote": "Fala."}],
                        "source_start_seconds": 1.0,
                        "source_end_seconds": 10.0,
                        "duration_seconds": 9.0,
                        "curation_status": "passed",
                        "human_decision": "approved",
                        "human_approval_version": 2,
                        "render_status": "passed",
                        "render_path": "renders/clip-legacy.mp4",
                        "reviews": [
                            {"reviewer_id": "rev-a", "role": "A", "status": "passa", "blind_first_round": True, "critical_blockers": [], "notes": ["ok"]},
                            {"reviewer_id": "rev-b", "role": "B", "status": "passa", "blind_first_round": True, "critical_blockers": [], "notes": ["ok"]},
                            {"reviewer_id": "rev-c", "role": "C", "status": "passa", "blind_first_round": True, "critical_blockers": [], "notes": ["ok"]},
                        ],
                        "presentation": {
                            "openingHook": {"model": "minimal", "lines": ["LEGADO"]},
                            "staticCameraX": 960.0,
                        },
                    }
                ],
            }
            v20_plan["clips"][0]["approval_snapshot_sha256"] = calculate_approval_snapshot(v20_plan, v20_plan["clips"][0])
            write_json(v20_plan_path, v20_plan)
            Gatekeeper().validator.validate(v20_plan)
            spec_res = build_spec(v20_plan_path, None, spec_out, ["clip-legacy"])
            self.assertEqual(spec_res["count"], 1)
            self.assertNotIn("captionPreset", vertical_props(v20_plan["clips"][0]))

    def test_acceptance_hdr_vs_sdr_merge_and_sync_drift_sample(self) -> None:
        # 1. Comparação HDR PQ vs SDR bt709
        hdr_stream = {"color_primaries": "bt2020", "color_transfer": "smpte2084", "color_space": "bt2020nc", "pix_fmt": "yuv420p10le"}
        sdr_stream = {"color_primaries": "bt709", "color_transfer": "bt709", "color_space": "bt709", "color_range": "tv", "pix_fmt": "yuv420p"}
        hdr_info = classify_color_profile(hdr_stream)
        sdr_info = classify_color_profile(sdr_stream)
        self.assertEqual(hdr_info["color_profile"], "hdr_pq")
        self.assertEqual(sdr_info["color_profile"], "sdr_bt709")
        hdr_flt, _ = social_sdr_color_filter(hdr_info)
        self.assertIn("tonemap", hdr_flt)

        # 2. Amostra com sincronismo conhecido + fusão explícita (A5/A6) + medição de drift
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "known_sync.mp4"
            _make_speech_and_person_mp4(src, duration=5.5)
            t_map = build_timeline_map(
                [
                    {"sourceStart": 0.2, "sourceEnd": 2.4, "kind": "question", "speaker": "host", "preserveQaTiming": True},
                    {"sourceStart": 3.0, "sourceEnd": 5.2, "kind": "answer", "speaker": "guest", "preserveQaTiming": True},
                ]
            )
            self.assertEqual(len(t_map["slices"]), 2)
            # Relação pergunta->resposta não pode antecipar áudio cortando a pergunta
            self.assertEqual(t_map["slices"][1]["j_cut_seconds"], 0.0)
            master_wav = root / "master.wav"
            assemble_master_audio(src, t_map, master_wav)
            muxed = root / "final.mp4"
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y",
                    "-ss", "0.2", "-t", "2.2", "-i", str(src),
                    "-ss", "3.0", "-t", "2.2", "-i", str(src),
                    "-i", str(master_wav),
                    "-filter_complex", "[0:v]setpts=PTS-STARTPTS[v0];[1:v]setpts=PTS-STARTPTS[v1];[v0][v1]concat=n=2:v=1:a=0,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv[vout]",
                    "-map", "[vout]", "-map", "2:a",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv",
                    "-c:a", "aac", "-shortest", str(muxed),
                ],
                check=True,
                capture_output=True,
            )
            sync = measure_av_sync(master_wav, muxed, float(t_map["total_duration_seconds"]), reference_offset_seconds=0.0)
            self.assertTrue(sync["passed"], f"Drift A/V detectado: {sync}")
            self.assertLessEqual(sync["max_abs_drift_ms"], 30.0)
            color_ok = verify_sdr_color_output(muxed)
            self.assertTrue(color_ok["tags_bt709_tv"])

            # Remapeia legendas sobre a fusão mantendo IDs de segmento
            remapped = remap_subtitles_for_timeline(
                [{"id": 10, "start": 3.2, "end": 4.8, "source_start": 3.2, "source_end": 4.8,
                  "text": "resposta", "words": [{"word": "resposta", "start": 3.2, "end": 3.6, "source_start": 3.2, "source_end": 3.6}]}],
                t_map,
            )
            self.assertEqual(len(remapped), 1)
            self.assertAlmostEqual(remapped[0]["words"][0]["start"], 2.4, places=2)


if __name__ == "__main__":
    unittest.main()
