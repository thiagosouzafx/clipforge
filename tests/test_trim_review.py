import json
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from clipforge.trim_review import changes, setup
from clipforge.runtime import write_json
from clipforge.studio import prepare_all


class TrimReviewTests(unittest.TestCase):
    def test_drag_boundaries_and_preserve_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            job = workspace / 'jobs' / 'episode'
            job.mkdir(parents=True)
            remotion = workspace / 'remotion'
            remotion.mkdir()
            (remotion / 'Root.tsx').write_text('export const Root = () => <>\n    </>;', encoding='utf8')
            (remotion / 'ClipReviewComposition.tsx').write_text('user edit', encoding='utf8')
            clip = {
                'id':'clip-01','version':2,'source_start_seconds':135.0,'source_end_seconds':165.0,
                'presentation': {
                    'showSubtitles': False,
                    'subtitleFontSize': 31,
                    'openingHook': {'model': 'podcast', 'lines': ['TESTE']},
                },
            }
            write_json(job/'edit-plan.json', {'clips':[clip]})
            manifest = [{'clip_id':'clip-01','headroom_start':100.0,'headroom_end':200.0,'relative_url':'proxies/a.mp4'}]
            with patch('clipforge.trim_review.get_passed_candidates', return_value=[clip]), patch('clipforge.trim_review.load_proxy_manifest', return_value=manifest):
                setup(job, workspace)
                self.assertEqual(changes(job, workspace), [])
                selection = remotion/'trim-edits'/'episode'/'clip-01.tsx'
                source = selection.read_text(encoding='utf8')
                source = source.replace('from={1050}', 'from={750}').replace('trimBefore={1050}', 'trimBefore={750}').replace('durationInFrames={900}', 'durationInFrames={1800}')
                selection.write_text(source, encoding='utf8')
                self.assertEqual(changes(job, workspace), [{'id':'clip-01','expected_version':2,'start':125.0,'end':185.0}])
                with self.assertRaises(ValueError):
                    setup(job, workspace)
                self.assertEqual(selection.read_text(encoding='utf8'), source)
                self.assertEqual((job/'trim-backup'/'ClipReviewComposition.tsx').read_text(encoding='utf8'), 'user edit')
                plan = json.loads((job/'edit-plan.json').read_text())
                plan['clips'][0]['version'] = 3
                write_json(job/'edit-plan.json', plan)
                with self.assertRaises(ValueError):
                    changes(job, workspace)
                plan['clips'][0]['editorial_version'] = 2
                write_json(job/'edit-plan.json', plan)
                self.assertEqual(changes(job, workspace), [{'id':'clip-01','expected_version':3,'start':125.0,'end':185.0}])

    def test_prepare_all_creates_trim_compositions_and_preserves_them_across_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            remotion = workspace / 'remotion'
            remotion.mkdir()
            (remotion / 'ClipReviewComposition.tsx').write_text('composition', encoding='utf8')
            first, second = (workspace / 'jobs' / name for name in ('first', 'second'))
            clip = {
                'id':'clip-01','version':2,'source_start_seconds':135.0,'source_end_seconds':165.0,
                'presentation': {
                    'showSubtitles': False,
                    'subtitleFontSize': 31,
                    'openingHook': {'model': 'podcast', 'lines': ['TESTE']},
                },
            }
            clip.update(start_seconds=135.0, end_seconds=165.0)
            for job in (first, second):
                write_json(job/'edit-plan.json', {'clips':[clip]})
            manifest = [{'clip_id':'clip-01','headroom_start':100.0,'headroom_end':200.0,'relative_url':'proxies/a.mp4'}]
            with (chdir(workspace),
                  patch('clipforge.studio.get_passed_candidates', return_value=[clip]),
                  patch('clipforge.trim_review.get_passed_candidates', return_value=[clip]),
                  patch('clipforge.studio.load_canonical_plan', return_value={}),
                  patch('clipforge.studio.load_proxy_manifest', return_value=manifest),
                  patch('clipforge.trim_review.load_proxy_manifest', return_value=manifest),
                  patch('clipforge.studio.resolve_source_video'),
                  patch('clipforge.studio.ensure_proxy_for_candidate'),
                  patch('clipforge.studio.export_subtitles_for_candidates'),
                  patch('clipforge.studio.validate_media_assets', return_value={'valid':True})):
                prepare_all(first)
                selection = remotion/'trim-edits'/'first'/'clip-01.tsx'
                edited = selection.read_text(encoding='utf8').replace('durationInFrames={900}', 'durationInFrames={930}')
                selection.write_text(edited, encoding='utf8')
                prepare_all(second)
                root = remotion/'Root.tsx'
                root_source = root.read_text(encoding='utf8')
                self.assertIn('./trim-edits/second/index', root_source)
                self.assertIn('showSubtitles: false', root_source)
                self.assertIn('subtitleFontSize: 31', root_source)
                self.assertNotIn('...{"showSubtitles"', root_source)
                self.assertIn('"openingHook": {"model": "podcast", "lines": ["TESTE"]}', root_source)
                prepare_all(first)
                self.assertIn('./trim-edits/first/index', root.read_text(encoding='utf8'))
                self.assertEqual(selection.read_text(encoding='utf8'), edited)


if __name__ == '__main__':
    unittest.main()
