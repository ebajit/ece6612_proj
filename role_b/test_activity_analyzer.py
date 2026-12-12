"""Offline tests: python -m unittest test_activity_analyzer -v"""
import json
import tempfile
import unittest
from pathlib import Path
from activity_analyzer import analyze_run


class ActivityAnalyzerTests(unittest.TestCase):
    def make_run(self, root, events, **metadata):
        folder = root / 'compat_honey_20261123T195908Z_test1234'
        folder.mkdir()
        base = {'run_id': folder.name, 'extension_slug': 'honey',
                'status': 'WORKFLOW_OK_ACTIVATION_UNVERIFIED',
                'extension_registration_verified': True,
                'extension_activation_verified': False,
                'network_request_count': sum(x.get('event') == 'request_metadata' for x in events),
                'external_request_hosts': {'api.example.invalid': 2},
                'stages_verified': ['home', 'product', 'cart', 'checkout']}
        base.update(metadata)
        (folder / 'metadata.json').write_text(json.dumps(base), encoding='utf-8')
        (folder / 'events.json').write_text(json.dumps(events), encoding='utf-8')
        (folder / 'canaries.json').write_text('{}', encoding='utf-8')
        return folder

    def test_external_hosts_and_stage_and_no_payload_claim(self):
        with tempfile.TemporaryDirectory() as d:
            events = [
                {'event': 'request_metadata', 'scheme': 'chrome-extension', 'host': 'abc'},
                {'event': 'navigation_started', 'stage': 'home'},
                {'event': 'request_metadata', 'scheme': 'http', 'host': '127.0.0.1', 'url': 'http://127.0.0.1:8765/'},
                {'event': 'request_metadata', 'scheme': 'https', 'host': 'api.example.invalid', 'url': None},
                {'event': 'action_started', 'stage': 'checkout'},
                {'event': 'request_metadata', 'scheme': 'https', 'host': 'api.example.invalid', 'url': None},
            ]
            run = analyze_run(self.make_run(Path(d), events))
            self.assertEqual(run['request_count'], 4)
            self.assertEqual(run['external_request_count'], 2)
            self.assertEqual(run['local_request_count'], 1)
            self.assertEqual(run['other_request_count'], 1)
            self.assertEqual(run['external_hosts_by_phase']['home']['api.example.invalid'], 1)
            self.assertEqual(run['external_hosts_by_phase']['checkout']['api.example.invalid'], 1)
            self.assertEqual(run['canary_transmission'], 'NOT_ASSESSED')
            self.assertFalse(run['extension_activation_verified'])
            self.assertEqual(run['warnings'], [])

    def test_mismatched_counts_get_warning(self):
        with tempfile.TemporaryDirectory() as d:
            events = [{'event': 'request_metadata', 'scheme': 'https', 'host': 'example.org'}]
            run = analyze_run(self.make_run(Path(d), events))
            self.assertTrue(run['warnings'])


if __name__ == '__main__':
    unittest.main()
