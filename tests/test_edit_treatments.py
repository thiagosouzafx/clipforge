import unittest
from clipforge.production import adaptive_props, check_item, validate_highlights, vertical_props


def candidate(i, voice):
    return {"id":f"clip-{i:02}","version":1,"title":voice,"central_idea":voice,
            "source_start_seconds":i*10,"source_end_seconds":i*10+4,"curation_status":"passed",
            "highlight":{"voice":voice,"creator_id":str(i)},
            "presentation":{"openingHook":{"model":"minimal","lines":["O que mudou?"]},
                            "staticCameraX":920,"editStyle":{"style":"relato",
                            "cues":[{"startFrame":10,"endFrame":40,"text":"Uma decisão"}]}}}


class EditTests(unittest.TestCase):
    def test_independent_voices_and_distinct_windows(self):
        clips = [candidate(i,voice) for i,voice in enumerate(("reporter","narrador","provocador"),1)]
        validate_highlights(clips)
        validate_highlights(clips[:2])  # destaque rejeitado na curadoria não bloqueia os outros
        dup = [dict(c) for c in clips]
        dup[1].update(source_start_seconds=dup[0]["source_start_seconds"], source_end_seconds=dup[0]["source_end_seconds"])
        with self.assertRaises(ValueError):
            validate_highlights(dup)
        clips[1]["highlight"]["creator_id"] = "1"
        with self.assertRaises(ValueError):
            validate_highlights(clips)

    def test_source_window_and_caption_parity(self):
        clip = candidate(1,"reporter")
        props = dict(vertical_props(clip),staticCameraX=920)
        check_item(clip,{"props":props})
        props["subtitleFontSize"] = 41
        with self.assertRaisesRegex(ValueError,"legenda"):
            check_item(clip,{"props":props})
        props["subtitleFontSize"] = 26
        props["editStyle"]["cues"][0]["cutawayFrame"] = 99
        with self.assertRaisesRegex(ValueError,"apoio"):
            check_item(clip,{"props":props})
        del props["editStyle"]["cues"][0]["cutawayFrame"]
        props["editStyle"]["cues"][0]["endFrame"] = 124
        with self.assertRaisesRegex(ValueError,"fora do corte"):
            check_item(clip,{"props":props})

    def test_framing_must_cover_trim_and_identify_the_shot(self):
        clip = candidate(1,"reporter")
        segment = {"startFrame":0,"endFrame":120,"sourceShotType":"wide_two_shot","activeSpeaker":"host","topCameraX":355}
        self.assertEqual(adaptive_props(clip,[segment])["segments"],[segment])
        with self.assertRaisesRegex(ValueError,"corte inteiro"):
            adaptive_props(clip,[dict(segment,endFrame=119)])
        with self.assertRaisesRegex(ValueError,"âncora"):
            adaptive_props(clip,[dict(segment,topCameraX=None)])

    def test_last_visible_frame_in_historical_switcher_map(self):
        clip = candidate(1,"reporter")
        base = {"source_shot_type":"guest_closeup","camera_x":920}
        shots = [dict(base,start_seconds=10,end_seconds=11.967),
                 dict(base,start_seconds=12,end_seconds=14)]
        normalized = adaptive_props(clip,shots)["segments"]
        self.assertEqual([(s["startFrame"],s["endFrame"]) for s in normalized], [(0,60),(60,120)])
