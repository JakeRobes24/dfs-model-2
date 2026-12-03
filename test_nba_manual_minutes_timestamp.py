"""Exercise the real manual NBA upload gate without launching Streamlit."""
import ast
from contextlib import nullcontext
from datetime import timedelta
from io import BytesIO
from pathlib import Path
import unittest

import pandas as pd
from evidence import validate_sources


class ManualMinutesTimestampTests(unittest.TestCase):
    def test_raw_offset_and_freshness_gate(self):
        cases = [
            ('Eastern', '2026-12-01T15:00:00-05:00', 30, 'provider'),
            ('UTC', '2026-12-01T20:30:00Z', 25, 'provider'),
            ('Naive', '2026-12-01T20:00:00', 31, 'provider'),
            ('Future', '2026-12-01T21:01:00Z', 31, 'provider'),
            ('Stale', '2026-12-01T14:59:00Z', 31, 'provider'),
            ('Malformed', 'not-a-dateZ', 31, 'provider'),
            ('Missing', '', 31, 'provider'),
            ('Invalid minutes', '2026-12-01T20:00:00Z', 49, 'provider'),
            ('Missing source', '2026-12-01T20:00:00Z', 31, ''),
        ]
        frame = pd.DataFrame(cases, columns=['player', 'observed_at', 'minutes', 'source'])
        warnings = []

        class UI:
            def expander(self, *args, **kwargs):
                return nullcontext()
            def file_uploader(self, *args, **kwargs):
                return BytesIO(frame.to_csv(index=False).encode()) if kwargs.get('key') == 'slate_manual_minutes' else None
            def caption(self, *args, **kwargs):
                pass
            def checkbox(self, *args, **kwargs):
                return False
            def slider(self, *args, **kwargs):
                return 7
            def warning(self, message):
                warnings.append(message)
            def error(self, message):
                raise AssertionError(message)

        tree = ast.parse(Path(__file__).with_name('site_ui.py').read_text(encoding='utf-8'))
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'manual_inputs')
        namespace = dict(st=UI(), pd=pd, timedelta=timedelta, validate_sources=validate_sources,
                         read_optional=lambda upload, *args, **kwargs: pd.read_csv(upload) if upload else None,
                         REQUIRED=set(), POLICY={'NBA': {'exclude_low_confidence': False, 'max_overlap': 7}})
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'site_ui.py', 'exec'), namespace)
        result = namespace['manual_inputs'](pd.Timestamp('2026-12-01T16:00:00-05:00'))
        accepted = result[0]
        self.assertEqual(accepted.player.tolist(), ['Eastern', 'UTC'])
        self.assertEqual(accepted.observed_at.tolist(), [
            pd.Timestamp('2026-12-01T20:00:00Z'),
            pd.Timestamp('2026-12-01T20:30:00Z'),
        ])
        self.assertEqual(len(warnings), 1)
        self.assertIn('7 minutes estimates', warnings[0])
        self.assertIn('timezone', warnings[0])
        self.assertEqual(frame.loc[2, 'observed_at'], '2026-12-01T20:00:00')


if __name__ == '__main__':
    unittest.main()
