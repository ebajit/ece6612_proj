import json
import tempfile
import unittest
from pathlib import Path
from cohort_lifecycle import EXTENSIONS, summarize_rows, write_cohort_report

class CohortTests(unittest.TestCase):
    def test_exact_cohort_no_supplementary_extension(self):
        self.assertEqual(set(EXTENSIONS), {'honey', 'capital_one', 'rakuten', 'student_beans'})

    def test_failed_run_is_retained(self):
        rows = summarize_rows('rakuten', {'status':'failed', 'reason':'missing snapshot'})
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row['status'] == 'NOT_AVAILABLE' for row in rows))

    def test_valid_run_summary(self):
        report = self.sample()
        rows = summarize_rows('honey', report)
        self.assertEqual([r['median_external_requests'] for r in rows], [140, 100, 130])
        self.assertEqual(rows[1]['pinned_version'], '19.8.0')

    def test_report_and_csv(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            results = {'honey': self.sample(), 'rakuten': {'status': 'failed', 'reason':'error'}}
            write_cohort_report(out, results, ['honey', 'rakuten'], 3, 20)
            text = (out / 'cohort_report.md').read_text()
            self.assertIn('NOT_ASSESSED', text)
            self.assertIn('100', text)
            self.assertIn('FAILED', text)
            self.assertEqual(len((out / 'cohort_trials_summary.csv').read_text().splitlines()), 7)

    def sample(self):
        conds = {}
        for c, med in [('first_launch_idle',140),('initialized_idle',100),('initialized_shopping',130)]:
            conds[c] = {'external_requests':{'n':3,'median':med,'min':med-2,'max':med+2},
                        'external_host_counts':{'median':20}}
        return {'status':'finished','data':{
            'batch':{'extension_version':'19.8.0','snapshot_sha256':'a'*64},
            'summary':{'by_condition':conds,'valid_repetitions':3,'requested_repetitions':3,
                       'paired_differences':{'shopping_minus_initialized_idle':{'median':30}},
                       'browser_versions_seen':['159.0']},
            'report_path':'C:/test/report.md'}}

if __name__=='__main__': unittest.main()
