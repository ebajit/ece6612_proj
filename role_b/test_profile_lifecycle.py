import tempfile
import unittest
from pathlib import Path
from profile_lifecycle import host_counts, safe_origin, summarize, compare, write_report


class LifecycleTests(unittest.TestCase):
    def test_url_redaction(self):
        self.assertEqual(safe_origin('https://user:pass@example.com/secret?token=123'), 'https://example.com')
        self.assertEqual(safe_origin('chrome-extension://abcdefghijklmnopabcdefghijklmnop/page?secret=1'),
                         'chrome-extension://abcdefghijklmnopabcdefghijklmnop')

    def test_metadata_host_counts(self):
        events = [
            {'event':'request', 'scheme':'https','host':'example.com','frame_hint':'external_page'},
            {'event':'request', 'scheme':'https','host':'example.com','frame_hint':'external_page'},
            {'event':'request', 'scheme':'http','host':'127.0.0.1','frame_hint':'local_storefront'},
        ]
        m = summarize({}, events)
        self.assertEqual(m['request_count'], 3)
        self.assertEqual(m['external_hosts'], {'example.com': 2})
        self.assertEqual(m['external_request_count'], 2)

    def make_cases(self):
        return {name: dict(run_id=name, status='COMPLETE', extension_registration_observed=True,
                    observation_seconds=20.01, request_count=3, external_request_count=2,
                    external_host_count=1, external_hosts={'example.com': count},
                    stages_verified=list(('home','product','cart','checkout')) if name == 'initialized_shopping' else [],
                    page_origins=['about:'], request_hints={'external_page':2},
                    warmup_status='COMPLETE' if name != 'first_launch_idle' else 'NOT_APPLICABLE')
                for name, count in [('first_launch_idle', 4),('initialized_idle', 2),('initialized_shopping', 3)]}

    def test_comparison_and_report(self):
        result = compare(self.make_cases())
        self.assertEqual(result['status'], 'DESCRIPTIVE_ONLY')
        self.assertEqual(result['hosts'][0]['initialized_shopping_minus_idle'], 1)
        with tempfile.TemporaryDirectory() as td:
            write_report(Path(td), result)
            self.assertTrue((Path(td)/'comparison.md').exists())
            self.assertTrue((Path(td)/'host_comparison.csv').exists())

    def test_unverified_is_inconclusive(self):
        cases = self.make_cases()
        cases['initialized_idle']['extension_registration_observed'] = False
        self.assertEqual(compare(cases)['status'], 'INCONCLUSIVE')
        cases = self.make_cases()
        cases['initialized_shopping']['observation_seconds'] = 27.0
        self.assertEqual(compare(cases)['status'], 'INCONCLUSIVE')

if __name__ == '__main__':
    unittest.main()
