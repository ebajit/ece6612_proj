import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from three_condition import compare_three, write_report


def record(case, status, hosts, count=10):
    return {'run_id': case, 'extension_slug': 'retailmenot' if case != 'baseline' else None,
            'status': status, 'external_request_hosts': hosts, 'request_count': count}


class ThreeConditionTests(unittest.TestCase):
    def setUp(self):
        self.base = record('baseline', 'BASELINE_WORKFLOW_OK', {})
        self.idle = record('idle', 'IDLE_REGISTRATION_OBSERVED', {'cdn.example': 3})
        self.active = record('shopping', 'WORKFLOW_OK_ACTIVATION_UNVERIFIED', {'cdn.example': 5, 'api.example': 2})

    def test_counts_and_host_classification(self):
        result = compare_three(self.base, self.idle, self.active)
        self.assertEqual(result['comparison_status'], 'DESCRIPTIVE_ONLY')
        self.assertEqual(result['counts']['extension_idle']['external_requests'], 3)
        self.assertEqual(result['counts']['extension_shopping']['external_requests'], 7)
        hosts = {h['host']: h for h in result['hosts']}
        self.assertEqual(hosts['cdn.example']['shopping_minus_idle'], 2)
        self.assertEqual(hosts['api.example']['classification'], 'observed_only_during_extension_shopping')

    def test_missing_registration_inconclusive(self):
        self.idle['status'] = 'INCONCLUSIVE'
        self.assertEqual(compare_three(self.base, self.idle, self.active)['comparison_status'], 'INCONCLUSIVE')

    def test_writes_artifacts(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'comparison'
            write_report(folder, compare_three(self.base, self.idle, self.active))
            for name in ('comparison.md', 'comparison.json', 'host_comparison.csv'):
                self.assertTrue((folder / name).is_file())


if __name__ == '__main__':
    unittest.main()
