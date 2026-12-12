import tempfile
import unittest
from pathlib import Path
from paired_baseline import compare, write_comparison


class PairedComparisonTests(unittest.TestCase):
    def setUp(self):
        self.baseline = {'run_id': 'baseline_1', 'status': 'BASELINE_WORKFLOW_OK',
                         'request_count': 5, 'external_request_hosts': {'a.test': 1, 'common.test': 2}}
        self.extension = {'run_id': 'extension_1', 'status': 'WORKFLOW_OK_ACTIVATION_UNVERIFIED',
                          'extension_slug': 'retailmenot', 'request_count': 12,
                          'external_request_hosts': {'common.test': 3, 'extension-only.test': 4}}

    def test_compare_counts_and_status(self):
        result = compare(self.baseline, self.extension)
        self.assertEqual(result['comparison_status'], 'DESCRIPTIVE_ONLY')
        by_host = {row['host']: row for row in result['hosts']}
        self.assertEqual(by_host['extension-only.test']['observation'], 'extension_run_only')
        self.assertEqual(by_host['a.test']['difference'], -1)
        self.assertEqual(by_host['common.test']['difference'], 1)
        self.assertEqual(result['baseline_external_requests'], 3)
        self.assertEqual(result['extension_external_requests'], 7)

    def test_inconclusive_when_activation_registration_missing(self):
        self.extension['status'] = 'INCONCLUSIVE'
        result = compare(self.baseline, self.extension)
        self.assertEqual(result['comparison_status'], 'INCONCLUSIVE')

    def test_output_files(self):
        with tempfile.TemporaryDirectory() as temp:
            write_comparison(Path(temp), compare(self.baseline, self.extension))
            self.assertTrue((Path(temp) / 'comparison.json').is_file())
            self.assertIn('extension-only.test', (Path(temp) / 'host_comparison.csv').read_text())
            self.assertIn('not a security verdict', (Path(temp) / 'comparison.md').read_text())


if __name__ == '__main__':
    unittest.main()
