import unittest
from activation_probe import compare, page_kind, safe_page_url


def record(name, status, duration=15.02):
    return {'run_id': name, 'status': status, 'actual_window_seconds': duration,
            'request_count': 3, 'external_request_hosts': {'example.net': 2},
            'request_frame_hints': {'frame_unavailable_or_worker': 2},
            'page_kinds_observed': ['browser_or_blank']}


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.runs = {
            'baseline_shopping': record('baseline', 'BASELINE_WORKFLOW_OK'),
            'extension_idle': record('idle', 'IDLE_REGISTRATION_OBSERVED'),
            'extension_shopping': record('shop', 'WORKFLOW_OK_ACTIVATION_UNVERIFIED'),
        }

    def test_comparable(self):
        result = compare(self.runs)
        self.assertEqual(result['status'], 'DESCRIPTIVE_ONLY')
        self.assertTrue(result['matched_observation_windows'])
        self.assertEqual(result['hosts'][0]['extension_idle'], 2)

    def test_unmatched_inconclusive(self):
        self.runs['extension_shopping']['actual_window_seconds'] = 17
        self.assertEqual(compare(self.runs)['status'], 'INCONCLUSIVE')

    def test_missing_registration_inconclusive(self):
        self.runs['extension_idle']['status'] = 'INCONCLUSIVE'
        self.assertEqual(compare(self.runs)['status'], 'INCONCLUSIVE')

    def test_privacy_redaction(self):
        value = safe_page_url('https://example.com/account?token=something')
        self.assertNotIn('something', value)
        self.assertNotIn('account', value)
        self.assertEqual(page_kind('chrome-extension://abc/index.html'), 'extension_page')
        self.assertEqual(page_kind('http://127.0.0.1:8765/product'), 'local_storefront')


if __name__ == '__main__':
    unittest.main()
