import tempfile
import unittest
from pathlib import Path

from clipforge.delivery import organize_delivery
from clipforge.publication import CTA
from clipforge.runtime import read_json, write_json


class DeliveryTests(unittest.TestCase):
    def test_organizes_only_approved_renders_and_uses_final_names_in_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            render = root / 'render.mp4'
            render.write_bytes(b'video')
            paragraph = ' '.join(['palavra'] * 25)
            second = ' '.join(['palavra'] * 16 + [CTA])
            clips = [{
                'id': 'clip-02', 'version': 3, 'title': 'Título: com / caracteres?',
                'render_status': 'passed', 'human_decision': 'approved', 'curation_status': 'passed',
                'render_path': str(render),
                'presentation': {'openingHook': {'lines': ['HOOK', 'FINAL']}},
                'social_copy': [paragraph, second],
            }, {
                'id': 'clip-04', 'version': 1, 'title': 'Ainda renderizando',
                'render_status': 'not_started', 'human_decision': 'approved', 'curation_status': 'passed',
                'presentation': {'openingHook': {'lines': ['OUTRO', 'HOOK']}},
                'social_copy': [paragraph, second],
            }]
            plan = root / 'edit-plan.json'
            write_json(plan, {'clips': clips})
            output = root / 'delivery'
            result = organize_delivery(plan, output, include_all_texts=True)
            self.assertEqual(result['count'], 1)
            filename = '02 - Título com caracteres.mp4'
            self.assertTrue((output / filename).is_file())
            copy = (output / 'textos-para-postagem.txt').read_text(encoding='utf-8')
            self.assertIn(f'Arquivo: {filename}', copy)
            all_copy = (output / 'textos-para-postagem-todos.txt').read_text(encoding='utf-8')
            self.assertEqual(all_copy.count('Arquivo: '), 2)
            self.assertEqual(read_json(output / 'manifesto-entrega.json')['count'], 1)


if __name__ == '__main__':
    unittest.main()
