import tempfile
import unittest
from pathlib import Path
from repeated_lifecycle import CONDITIONS, aggregate, trial_order, write_reports, staged_extension
from batch_activation import hash_tree


def repetition(n, a=135, b=122, c=148, invalid=None):
    counts = {'first_launch_idle': a, 'initialized_idle': b, 'initialized_shopping': c}
    cases = {}
    for condition in CONDITIONS:
        cases[condition] = {
            'run_id': f'{n}_{condition}',
            'status': 'COMPLETE', 'extension_registration_observed': True,
            'stages_verified': ['home','product','cart','checkout'] if condition == 'initialized_shopping' else [],
            'external_request_count': counts[condition], 'request_count': counts[condition] + 8,
            'external_host_count': 1, 'external_hosts': {'example.invalid': counts[condition]},
            'observation_seconds': 20.01, 'warmup_status': 'COMPLETE',
            'browser_version': '159.0.1',
        }
    return {'repetition': n, 'order': CONDITIONS,
            'cases': cases, 'comparison': {'status': invalid or 'DESCRIPTIVE_ONLY'}}


class RepeatedLifecycleTests(unittest.TestCase):
    def test_short_path_staging_keeps_snapshot_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as base:
            root = Path(base)
            src = root / 'evidence' / 'extension_snapshot'
            (src / 'assets' / 'icons').mkdir(parents=True)
            (src / 'manifest.json').write_text('{"manifest_version":3}', encoding='utf-8')
            (src / 'assets' / 'icons' / 'icon.png').write_bytes(b'example png bytes')
            digest, n = hash_tree(src)
            with staged_extension(src, digest, root) as (staged, count):
                self.assertNotEqual(src, staged)
                self.assertEqual(count, n)
                self.assertEqual(hash_tree(staged), (digest, n))
                self.assertTrue((staged / 'assets' / 'icons' / 'icon.png').is_file())
                copied = staged
            self.assertFalse(copied.exists())
            self.assertTrue((src / 'assets' / 'icons' / 'icon.png').is_file())

    def test_staging_rejects_changed_files_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as base:
            root = Path(base)
            src = root / 'snapshot'
            src.mkdir()
            (src / 'manifest.json').write_text('original', encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError, 'does not match'):
                with staged_extension(src, '0' * 64, root):
                    self.fail('Should not reach browser launch')
            self.assertEqual(sorted(p.name for p in root.iterdir()), ['snapshot'])

    def test_order_is_reproducible_and_balanced(self):
        a, b = trial_order(6, 42), trial_order(6, 42)
        self.assertEqual(a, b)
        self.assertTrue(all(set(order) == set(CONDITIONS) for order in a))
        self.assertEqual({c: sum(order[0] == c for order in a) for c in CONDITIONS},
                         {c: 2 for c in CONDITIONS})

    def test_paired_statistics(self):
        result = aggregate([repetition(1, 135, 122, 148), repetition(2, 140, 128, 152)])
        self.assertEqual(result['valid_repetitions'], 2)
        self.assertEqual(result['by_condition']['initialized_idle']['external_requests']['median'], 125)
        self.assertEqual(result['paired_differences']['shopping_minus_initialized_idle']['median'], 25)
        self.assertEqual(result['by_condition']['initialized_shopping']['host_presence_across_valid_repetitions']['example.invalid'], 2)

    def test_inconclusive_is_preserved(self):
        result = aggregate([repetition(1), repetition(2, invalid='INCONCLUSIVE')])
        self.assertEqual(result['requested_repetitions'], 2)
        self.assertEqual(result['valid_repetitions'], 1)
        self.assertEqual(len(result['excluded_repetitions']), 1)
        self.assertEqual(result['paired_differences']['shopping_minus_initialized_idle']['n'], 1)

    def test_reports_include_all_runs(self):
        reps = [repetition(1), repetition(2, invalid='INCONCLUSIVE')]
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            batch = {'extension': 'retailmenot', 'extension_version': '6.2.1',
                     'snapshot_sha256': 'f'*64, 'window_seconds': 20, 'seed': 42}
            write_reports(out, batch, reps, aggregate(reps))
            self.assertEqual((out / 'trials.csv').read_text().count('example.invalid'), 0)
            self.assertEqual(len((out / 'trials.csv').read_text().splitlines()), 7)
            self.assertIn('Inconclusive repetitions', (out / 'report.md').read_text())


if __name__ == '__main__':
    unittest.main()
