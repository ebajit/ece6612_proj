import json
import tempfile
import unittest
from pathlib import Path

from evidence_bridge import write_handoff


class HandoffTests(unittest.TestCase):
    def make_run(self, stage_complete=True, witness=True):
        tmp = tempfile.TemporaryDirectory()
        folder = Path(tmp.name) / 'm10_retailmenot_20261125T222013Z_827644eb'
        folder.mkdir()
        rid = folder.name
        stages = ['home','product','cart','checkout'] if stage_complete else ['home','product']
        meta = {'run_id': rid, 'extension_slug': 'retailmenot',
                'status': 'LOCALHOST_EXTENSION_JS_OBSERVED' if witness else 'WORKFLOW_OK_EXECUTION_UNVERIFIED',
                'extension_js_execution_on_localhost': 'OBSERVED' if witness else 'UNVERIFIED',
                'extension_registration_observed': witness, 'stages_verified': stages}
        events = []
        for stage in stages:
            events += [{'timestamp':'2026-11-25T22:20:15+00:00','event':'stage_started','stage':stage},
                       {'timestamp':'2026-11-25T22:20:16+00:00','event':'stage_verified','stage':stage}]
        witnesses = [{'timestamp':'2026-11-25T22:20:15+00:00', 'frame_id':'abc',
                      'world_name':'RetailMeNot', 'is_default':False}] if witness else []
        for name, content in [('metadata.json',meta), ('events.json',events), ('witnesses.json',witnesses)]:
            (folder/name).write_text(json.dumps(content), encoding='utf-8')
        return tmp, folder

    def test_ready_same_run(self):
        temp, folder = self.make_run()
        with temp:
            result, _ = write_handoff(folder)
            self.assertEqual(result['handoff_status'], 'READY_FOR_INDEPENDENT_CAPTURE_CORRELATION')
            self.assertEqual(result['payload_analysis'], 'NOT_ASSESSED')
            self.assertEqual(result['witness_count'], 1)
            self.assertEqual(len((folder/'stage_timeline.csv').read_text().splitlines()), 9)
            c = json.loads((folder/'canaries.json').read_text())
            self.assertIn(folder.name, c['values']['email']['value'])
            self.assertFalse(c['values']['payment_test_number']['run_unique'])

    def test_incomplete_stages_are_inconclusive(self):
        temp, folder = self.make_run(stage_complete=False)
        with temp:
            result, _ = write_handoff(folder)
            self.assertEqual(result['handoff_status'], 'INCONCLUSIVE')

    def test_no_witness_is_unverified_not_no_access(self):
        temp, folder = self.make_run(witness=False)
        with temp:
            result, _ = write_handoff(folder)
            self.assertFalse(result['localhost_extension_world_observed'])
            self.assertEqual(result['dom_read'], 'NOT_ASSESSED')

    def test_mismatched_run_rejected(self):
        temp, folder = self.make_run()
        with temp:
            p = folder / 'metadata.json'
            metadata = json.loads(p.read_text())
            metadata['run_id'] = 'm10_other'
            p.write_text(json.dumps(metadata))
            with self.assertRaises(ValueError):
                write_handoff(folder)


if __name__ == '__main__':
    unittest.main()
