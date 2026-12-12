import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from activation_handoff import match_pattern, manifest_analysis, evidence_analysis, run


class Milestone9Tests(unittest.TestCase):
    def test_match_patterns(self):
        self.assertTrue(match_pattern('<all_urls>', 'http://127.0.0.1:8765/checkout'))
        self.assertTrue(match_pattern('*://*/*', 'http://127.0.0.1:8765/checkout'))
        self.assertFalse(match_pattern('https://*.amazon.com/*', 'http://127.0.0.1:8765/checkout'))
        self.assertTrue(match_pattern('*://*.example.com/*', 'https://example.com/x'))

    def test_static_matching_not_execution(self):
        m = {'manifest_version': 3, 'permissions': ['scripting'],
             'content_scripts': [{'matches': ['*://*/*'], 'js': ['content.js']}]}
        analysis = manifest_analysis(m, 'http://127.0.0.1:8765/checkout')
        self.assertEqual(analysis['content_scripts'][0]['match_assessment'], 'DECLARED_STATIC_MATCH_POSSIBLE')
        self.assertEqual(analysis['scope_conclusion'], 'CAPABILITY_ONLY_NOT_EXECUTION')
        self.assertTrue(analysis['dynamic_injection_possible'])

    def test_handoff_from_synthetic_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            extension = base / 'extension'
            extension.mkdir()
            (extension / 'manifest.json').write_text(json.dumps({'manifest_version':3,'version':'1.0'}))
            inventory = base / 'inventory.csv'
            inventory.write_text('slug,status,path,original_id\nretailmenot,FOUND,' + str(extension) + ',abcd\n')
            probe = base / 'probe'
            for case in ('baseline_shopping', 'extension_idle', 'extension_shopping'):
                folder = probe / ('m8_' + case + '_20261125T000000Z_xxxx')
                folder.mkdir(parents=True)
                (folder / 'metadata.json').write_text(json.dumps({'run_id': folder.name, 'case':case,
                    'extension_slug':None if case == 'baseline_shopping' else 'retailmenot',
                    'status':'WORKFLOW_OK_ACTIVATION_UNVERIFIED','registration_observed':case!='baseline_shopping'}))
                (folder / 'events.json').write_text(json.dumps([
                    {'event':'stage_started','stage':'home','timestamp':'2026-11-25T00:00:00Z'},
                    {'event':'page_navigated', 'kind':'external_page', 'url':'https://example.com/private?secret=1'},
                    {'event':'request_metadata', 'scheme':'https','host':'example.com','frame_hint':'external_page'}]))
            args = SimpleNamespace(inventory=inventory, extension='retailmenot',
                site_url='http://127.0.0.1:8765/checkout', probe_root=probe, output=base/'out')
            self.assertEqual(run(args), 0)
            result = json.loads((base/'out'/'handoff.json').read_text())
            self.assertEqual(result['canary_assessment'], 'NOT_ASSESSED')
            self.assertEqual(result['runs']['extension_idle']['external_request_hosts']['example.com'], 1)
            self.assertNotIn('private', (base/'out'/'report.md').read_text())
            self.assertTrue((base/'out'/'stage_timeline.csv').is_file())


if __name__ == '__main__':
    unittest.main()
