import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from clipforge.evidence import apply_adjustments
from clipforge.finishing import (
    assemble_master_audio,
    build_timeline_map,
    classify_color_profile,
    measure_audio_interval,
    measure_av_sync,
    mux_master_audio,
    propose_acoustic_snap,
    propose_localized_gains,
    remap_presentation_for_timeline,
    remap_subtitles_for_timeline,
    render_localized_audio_preview,
    run_numeric_qc,
    snap_word_tails,
    social_sdr_color_filter,
    verify_sdr_color_output,
)
from clipforge.gatekeeper import editorial_digest
from clipforge.inspector import MediaInspector
from clipforge.runtime import write_json


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=45)


class TestA1AcousticSnap(unittest.TestCase):
    def test_propose_acoustic_snap_and_word_tail_trim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            src = d / "speech_burst.mp4"
            # 0.70s silêncio + 1.20s voz/tom + 0.70s silêncio (total 2.60s)
            _run([
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=2.6",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.2",
                "-filter_complex", "[1:a]adelay=700|700,apad=pad_dur=0.7[aout]",
                "-map", "0:v", "-map", "[aout]",
                "-t", "2.6", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", str(src),
            ])
            snap = propose_acoustic_snap(src, 0.45, 2.15, window_seconds=0.8)
            self.assertTrue(snap["available"])
            self.assertTrue(snap["start_unambiguous"])
            self.assertTrue(snap["end_unambiguous"])
            # Voz começa em ~0.70s -> pad 0.06 -> ~0.64s; termina em ~1.90s -> pad 0.08 -> ~1.98s
            self.assertAlmostEqual(snap["snapped_start"], 0.64, delta=0.12)
            self.assertAlmostEqual(snap["snapped_end"], 1.98, delta=0.12)

            # Curadoria (não manual) deve aplicar snap automaticamente; trim manual respeita escolha
            plan_path = d / "edit-plan.json"
            t_path = d / "transcript.json"
            write_json(t_path, {"language": "pt", "duration_seconds": 2.6, "segments": [
                {"id": 0, "start": 0.7, "end": 2.55, "source_start": 0.7, "source_end": 2.55, "text": "teste",
                 "words": [{"word": "teste", "start": 0.7, "end": 2.55, "source_start": 0.7, "source_end": 2.55}]}
            ]})
            plan = {
                "schema_version": "2.1",
                "project_id": "snap-test",
                "source": {"path": str(src), "duration_seconds": 2.6},
                "duration_policy": {"mode": "natural", "min_seconds": 1, "max_seconds": 60, "preferred_seconds": 2},
                "clips": [{
                    "id": "clip-01", "version": 1, "title": "Teste", "hook": "h", "central_idea": "c",
                    "development": "d", "ending": "e", "editorial_reason": "r", "evidence": [],
                    "source_start_seconds": 0.40, "source_end_seconds": 2.20, "duration_seconds": 1.80,
                    "curation_status": "passed", "human_decision": "pending", "render_status": "not_started",
                    "reviews": [],
                }],
            }
            plan["clips"][0]["human_editorial_approval"] = {
                "version": 1, "editorial_sha256": editorial_digest(plan, plan["clips"][0]), "notes": "ok"
            }
            write_json(plan_path, plan)
            req = d / "req.json"
            write_json(req, [{"id": "clip-01", "expected_version": 1, "start": 0.45, "end": 2.15}])
            res = apply_adjustments(plan_path, t_path, req, respect_manual_trim=False)
            self.assertAlmostEqual(res["changes"][0]["after"][0], snap["snapped_start"], places=3)

            # Encurtar cauda esticada da palavra preserva ~55 ms após início do silêncio (~1.90s)
            segs = json.loads(t_path.read_text(encoding="utf-8"))["segments"]
            trimmed = snap_word_tails(segs, src)
            self.assertEqual(len(trimmed), 1)
            self.assertAlmostEqual(trimmed[0]["new_end"], 1.955, delta=0.10)


class TestA2LocalizedVolume(unittest.TestCase):
    def test_proposes_gain_and_preserves_deliberate_aside(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            wav = d / "speech_levels.wav"
            # 3 frases: normal (-14dB eq), baixa acidental (-7dB abaixo), aparte suave (-16dB abaixo)
            _run([
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "sine=frequency=320:duration=1.0",
                "-f", "lavfi", "-i", "sine=frequency=320:duration=1.0",
                "-f", "lavfi", "-i", "sine=frequency=320:duration=1.0",
                "-filter_complex",
                "[0:a]volume=0.25[a0];[1:a]volume=0.10[a1];[2:a]volume=0.03[a2];[a0][a1][a2]concat=n=3:v=0:a=1[out]",
                "-map", "[out]", "-ar", "48000", str(wav),
            ])
            phrases = [
                {"start": 0.05, "end": 0.95, "speaker": "host", "text": "Fala normal"},
                {"start": 1.05, "end": 1.95, "speaker": "host", "text": "Trecho baixo acidental"},
                {"start": 2.05, "end": 2.95, "speaker": "host", "text": "Aparte bem baixo"},
            ]
            # Adiciona uma 2a frase normal para ancorar a mediana do falante no nível típico (-14 dB)
            wav2 = d / "speech_levels_ref.wav"
            _run([
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "sine=frequency=320:duration=1.0",
                "-f", "lavfi", "-i", "sine=frequency=320:duration=1.0",
                "-f", "lavfi", "-i", "sine=frequency=320:duration=1.0",
                "-f", "lavfi", "-i", "sine=frequency=320:duration=1.0",
                "-filter_complex",
                "[0:a]volume=0.25[a0];[1:a]volume=0.25[a1];[2:a]volume=0.09[a2];[3:a]volume=0.03[a3];"
                "[a0][a1][a2][a3]concat=n=4:v=0:a=1[out]",
                "-map", "[out]", "-ar", "48000", str(wav2),
            ])
            phrases2 = [
                {"start": 0.05, "end": 0.95, "speaker": "host", "text": "Normal 1"},
                {"start": 1.05, "end": 1.95, "speaker": "host", "text": "Normal 2"},
                {"start": 2.05, "end": 2.95, "speaker": "host", "text": "Baixo acidental"},
                {"start": 3.05, "end": 3.95, "speaker": "host", "text": "Aparte baixo"},
            ]
            gains = propose_localized_gains(wav2, phrases2)
            accidental = next(g for g in gains if abs(g["startSeconds"] - 2.05) < 0.05)
            aside = next(g for g in gains if abs(g["startSeconds"] - 3.05) < 0.05)
            self.assertTrue(accidental["enabled"])
            self.assertGreater(accidental["gainDb"], 3.0)
            self.assertTrue(aside["preserveAside"])
            self.assertFalse(aside["enabled"])
            self.assertEqual(aside["gainDb"], 0.0)

            preview_wav = d / "preview_leveled.wav"
            res = render_localized_audio_preview(wav2, 0.0, 4.0, gains, preview_wav)
            self.assertTrue(res["filter_applied"])
            leveled_accidental = measure_audio_interval(preview_wav, 2.2, 2.8)
            orig_accidental = measure_audio_interval(wav2, 2.2, 2.8)
            self.assertGreater(leveled_accidental["mean_volume_db"], orig_accidental["mean_volume_db"] + 2.5)
            self.assertLessEqual(leveled_accidental["max_volume_db"], -1.0)


class TestA3ColorAndInspector(unittest.TestCase):
    def test_classify_all_color_profiles(self) -> None:
        self.assertEqual(classify_color_profile({"color_primaries": "bt2020", "color_transfer": "smpte2084", "color_space": "bt2020nc"})["color_profile"], "hdr_pq")
        self.assertEqual(classify_color_profile({"color_primaries": "bt2020", "color_transfer": "arib-std-b67", "color_space": "bt2020nc"})["color_profile"], "hdr_hlg")
        self.assertEqual(classify_color_profile({"color_primaries": "bt2020", "color_transfer": "bt709", "color_space": "bt2020nc"})["color_profile"], "sdr_wide_gamut")
        self.assertEqual(classify_color_profile({"pix_fmt": "yuv422p10le", "tags": {"handler_name": "Sony SLog3"}})["color_profile"], "log_camera")
        self.assertEqual(classify_color_profile({"color_primaries": "bt709", "color_transfer": "bt709", "color_space": "bt709", "color_range": "tv"})["color_profile"], "sdr_bt709")
        self.assertEqual(classify_color_profile({})["color_confidence"], "low")

    def test_inspector_and_sdr_conversion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            hdr_wide = d / "wide.mp4"
            _run([
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=1.0",
                "-vf", "colorspace=all=bt2020:iall=bt709,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc",
                "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(hdr_wide),
            ])
            insp = MediaInspector().inspect(hdr_wide, compute_hash=False)
            self.assertEqual(insp.primary_video_stream.color_profile, "hdr_pq")
            self.assertEqual(insp.primary_video_stream.color_confidence, "high")

            flt, flags = social_sdr_color_filter(insp.primary_video_stream.to_dict())
            self.assertIsNotNone(flt)
            sdr = d / "sdr.mp4"
            _run(["ffmpeg", "-v", "error", "-y", "-i", str(hdr_wide), "-vf", f"{flt},setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv", "-c:v", "libx264", "-preset", "ultrafast", *flags, str(sdr)])
            chk = verify_sdr_color_output(sdr)
            self.assertTrue(chk["tags_bt709_tv"])
            self.assertTrue(chk["passed"])


class TestA4A5A6MasterQcAndMontage(unittest.TestCase):
    def test_master_audio_loudness_sync_and_qc_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            src = d / "pulse_src.mp4"
            # Pulsos modulados (speech-like bursts) para medição real de envelope A/V no início, meio e fim
            _run([
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=30:duration=4.0",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4.0",
                "-af", "atempo=1.0,tremolo=f=3.0:d=0.85,volume=0.8",
                "-c:v", "libx264", "-preset", "ultrafast",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv",
                "-pix_fmt", "yuv420p", "-c:a", "aac", str(src),
            ])
            tmap = build_timeline_map([{"sourceStart": 0.0, "sourceEnd": 4.0}])
            wav = d / "master.wav"
            assemble_master_audio(src, tmap, wav)
            final = d / "final.mp4"
            mux_master_audio(
                src,
                wav,
                final,
                color_flags=["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"],
            )
            qc = run_numeric_qc(
                final,
                expected_duration=4.0,
                expected_width=1080,
                expected_height=1920,
                reference_audio_media=src,
                reference_video_frame_media=src,
                require_bt709_tv=True,
            )
            self.assertTrue(qc["passed"], qc)
            self.assertAlmostEqual(qc["loudness"]["integrated_lufs"], -14.0, delta=1.0)
            self.assertLessEqual(qc["loudness"]["true_peak_dbtp"], -1.0)
            self.assertGreaterEqual(qc["sync"]["evaluable_windows"], 2)
            self.assertTrue(qc["sync"]["passed"])

            # Confirma detecção de dessincronia proposital (+100 ms) no sync check
            desynced = d / "desync.mp4"
            _run([
                "ffmpeg", "-v", "error", "-y", "-i", str(src), "-i", str(wav),
                "-map", "0:v", "-map", "1:a", "-af", "adelay=95|95", "-t", "4.0",
                "-c:v", "copy", "-c:a", "aac", str(desynced),
            ])
            sync_bad = measure_av_sync(src, desynced, 4.0)
            self.assertFalse(sync_bad["passed"])
            self.assertGreater(sync_bad["max_abs_drift_ms"], 45.0)

    def test_a6_timeline_map_jcut_rules_and_remapping(self) -> None:
        transcript = {
            "segments": [
                {
                    "id": 0, "start": 10.0, "end": 13.0, "source_start": 10.0, "source_end": 13.0,
                    "text": "Você voltou?",
                    "words": [
                        {"word": "Você", "start": 10.0, "end": 10.4, "source_start": 10.0, "source_end": 10.4},
                        {"word": "voltou?", "start": 10.5, "end": 12.9, "source_start": 10.5, "source_end": 12.9},
                    ],
                },
                {
                    "id": 1, "start": 20.0, "end": 23.0, "source_start": 20.0, "source_end": 23.0,
                    "text": "Eu tinha prometido.",
                    "words": [
                        {"word": "Eu", "start": 20.05, "end": 20.2, "source_start": 20.05, "source_end": 20.2},
                        {"word": "tinha", "start": 20.25, "end": 20.6, "source_start": 20.25, "source_end": 20.6},
                        {"word": "prometido.", "start": 20.65, "end": 22.8, "source_start": 20.65, "source_end": 22.8},
                    ],
                },
                {
                    "id": 2, "start": 35.0, "end": 39.0, "source_start": 35.0, "source_end": 39.0,
                    "text": "E nunca mais parei.",
                    "words": [
                        {"word": "E", "start": 35.4, "end": 35.55, "source_start": 35.4, "source_end": 35.55},
                        {"word": "nunca", "start": 35.6, "end": 36.1, "source_start": 35.6, "source_end": 36.1},
                    ],
                },
            ]
        }
        # Corte 0->1: pergunta ('Você voltou?') zera J-cut; Corte 1->2: margem livre antes de 35.4 permite J-cut 4 frames
        intervals = [
            {"sourceStart": 10.0, "sourceEnd": 13.0},
            {"sourceStart": 20.0, "sourceEnd": 23.0},
            {"sourceStart": 35.0, "sourceEnd": 39.0},
        ]
        t_map = build_timeline_map(intervals, transcript=transcript, fade_ms=25.0, desired_j_cut_frames=4)
        self.assertEqual(t_map["slices"][1]["j_cut_frames"], 0)
        self.assertEqual(t_map["slices"][1]["j_cut_reason"], "zeroed_qa_or_speaker_turn")
        self.assertEqual(t_map["slices"][2]["j_cut_frames"], 4)
        self.assertEqual(t_map["slices"][2]["j_cut_reason"], "applied_j_cut")
        self.assertLessEqual(t_map["fade_ms"], 30.0)

        remapped_subs = remap_subtitles_for_timeline(transcript["segments"], t_map)
        self.assertAlmostEqual(remapped_subs[1]["start"], 3.0, places=2)
        self.assertAlmostEqual(remapped_subs[2]["words"][0]["start"], 6.4, places=2)

        remapped_pres = remap_presentation_for_timeline(
            {
                "coverFrame": 15,
                "emphasisWords": [{"segmentId": 2, "wordIndex": 1, "word": "nunca", "sourceStart": 35.6}],
            },
            t_map,
        )
        self.assertAlmostEqual(remapped_pres["emphasisWords"][0]["sourceStart"], 6.6, places=2)


if __name__ == "__main__":
    unittest.main()
