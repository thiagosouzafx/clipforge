"""Planos manuais (presentation.scenes) medidos contra o corte editado, não contra o intervalo bruto.

Caso real (culto 13/12, clip-20): corte de 3287,13 a 3322,63 s com 8 trechos; a saída tem 858 quadros (28,6 s), o
intervalo bruto 1065. Os planos cobriam 858 e o render do lote todo parava em "os planos não cobrem a duração".
"""
import unittest

from clipforge.scene_framing import framing_props, output_frames, remap_scenes, scenes_problem

IVS = [(3287.133333, 3291.5), (3292.9, 3294.466667), (3295.233333, 3299.733333), (3301.066667, 3304.066667),
       (3304.966667, 3309.7), (3310.833333, 3312.433333), (3312.933333, 3314.833333), (3315.7, 3322.633333)]


def clip_with(scenes, ivs=IVS):
    return {"id": "clip-20", "source_start_seconds": ivs[0][0], "source_end_seconds": ivs[-1][1],
            "presentation": {"sourceIntervals": [{"sourceStart": a, "sourceEnd": b, "jCutFrames": 0} for a, b in ivs],
                             "scenes": scenes}}


def tiles(total, step=3, cam=960):
    return [{"startFrame": f, "endFrame": min(total, f + step), "cameraX": cam + f % 7} for f in range(0, total, step)]


class SceneFramingTest(unittest.TestCase):
    def test_edited_duration_not_raw_range(self):
        clip = clip_with(tiles(858))
        self.assertEqual(output_frames(clip), 858)
        self.assertIsNone(scenes_problem(clip))
        props = framing_props(clip, warn=False)
        self.assertEqual(len(props["scenes"]), len(tiles(858)))
        self.assertFalse(props["containSource"])

    def test_raw_range_when_no_intervals(self):
        clip = {"id": "c", "source_start_seconds": 10.0, "source_end_seconds": 20.0,
                "presentation": {"scenes": tiles(300)}}
        self.assertIsNone(scenes_problem(clip))

    def test_stale_scenes_fall_back_to_auto(self):
        clip = clip_with(tiles(1065))  # cobre o bruto, não o editado
        self.assertIn("858", scenes_problem(clip))
        props = framing_props(clip, warn=False)
        self.assertNotIn("scenes", props)
        self.assertTrue(props["containSource"])

    def test_gap_is_a_problem(self):
        bad = tiles(858)
        bad[3]["startFrame"] += 1
        self.assertIn("lacuna", scenes_problem(clip_with(bad)))

    def test_remap_follows_source_time(self):
        old = [{"sourceStart": 0.0, "sourceEnd": 10.0}]
        scenes = [{"startFrame": 0, "endFrame": 150, "cameraX": 500}, {"startFrame": 150, "endFrame": 300, "cameraX": 1400}]
        # Tira o primeiro segundo e o trecho 4-6 s: sobra 1-4 s (câmera 500) e 6-10 s (câmera 1400).
        new = [{"sourceStart": 1.0, "sourceEnd": 4.0}, {"sourceStart": 6.0, "sourceEnd": 10.0}]
        out = remap_scenes(scenes, old, new)
        self.assertEqual(out, [{"startFrame": 0, "endFrame": 90, "cameraX": 500},
                               {"startFrame": 90, "endFrame": 210, "cameraX": 1400}])
        clip = clip_with(out, [(1.0, 4.0), (6.0, 10.0)])
        self.assertIsNone(scenes_problem(clip))

    def test_remap_extended_border_uses_nearest(self):
        old = [{"sourceStart": 2.0, "sourceEnd": 4.0}]
        scenes = [{"startFrame": 0, "endFrame": 60, "cameraX": 700}]
        out = remap_scenes(scenes, old, [{"sourceStart": 1.0, "sourceEnd": 5.0}])
        self.assertEqual(out, [{"startFrame": 0, "endFrame": 120, "cameraX": 700}])

    def test_remap_refuses_already_stale(self):
        old = [{"sourceStart": 0.0, "sourceEnd": 10.0}]
        self.assertIsNone(remap_scenes(tiles(250), old, [{"sourceStart": 0.0, "sourceEnd": 9.0}]))


if __name__ == "__main__":
    unittest.main()
