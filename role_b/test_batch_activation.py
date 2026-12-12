import json
import tempfile
import unittest
from pathlib import Path

from batch_activation import choose_record, hash_tree, summarize, trial_row, write_reports


class BatchActivationTests(unittest.TestCase):
    def test_snapshot_hash_changes_with_file_content(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'a.txt').write_text('a', encoding='utf8')
            h1, n = hash_tree(root)
            self.assertEqual(n, 1)
            (root / 'a.txt').write_text('b', encoding='utf8')
            h2, _ = hash_tree(root)
            self.assertNotEqual(h1, h2)

    def test_choose_available_version(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            a = p / '1'; b = p / '2'
            a.mkdir(); b.mkdir()
            (b / 'manifest.json').write_text('{}', encoding='utf8')
            found = choose_record([{'slug':'e','status':'FOUND','path':str(a)},
                                   {'slug':'e','status':'FOUND','path':str(b)}], 'e')
            self.assertEqual(found['path'], str(b))
            with self.assertRaises(ValueError):
                choose_record([{'slug':'other','status':'FOUND','path':str(b)}], 'e')

    def test_summary_preserves_inconclusive_and_unverified(self):
        snapshot = {'extension_version':'1.0', 'snapshot_sha256':'abc'}
        rows = [trial_row('batch','retailmenot',1,{'status':'LOCALHOST_EXTENSION_JS_OBSERVED',
                    'stages_verified':['home','product','cart','checkout'],
                    'extension_registration_observed':True,
                    'extension_js_execution_on_localhost':'OBSERVED','witness_count':4}, 'path1',snapshot),
                trial_row('batch','retailmenot',2,{'status':'WORKFLOW_OK_EXECUTION_UNVERIFIED',
                    'stages_verified':['home','product','cart','checkout'],
                    'extension_registration_observed':True, 'witness_count':0}, 'path2',snapshot),
                trial_row('batch','retailmenot',3,{'status':'INCONCLUSIVE',
                    'stages_verified':['home'],'reason':'timeout'}, 'path3',snapshot)]
        report = summarize(rows)[0]
        self.assertEqual(report['trials'], 3)
        self.assertEqual(report['valid_registered_workflows'], 2)
        self.assertEqual(report['observed_extension_world_trials'], 1)
        self.assertEqual(report['inconclusive_trials'], 1)
        self.assertEqual(report['execution_unverified_trials'], 2)
        self.assertEqual(report['witness_range_valid_trials'], [0,4])

    def test_report_writes_csv_json_markdown(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            meta = {'batch_id':'batch1','started_at':'now','finished_at':'later',
                    'trials_per_extension':1,'pause_ms':500,'headless':False}
            row = trial_row('batch1','honey',1,{'status':'INCONCLUSIVE',
                'stages_verified':[], 'reason':'test'}, '', {})
            write_reports(out,meta,[row])
            self.assertEqual(len(json.loads((out/'summary.json').read_text())['trials']),1)
            self.assertIn('INCONCLUSIVE', (out/'report.md').read_text())
            self.assertIn('honey', (out/'trials.csv').read_text())


if __name__ == '__main__':
    unittest.main()
