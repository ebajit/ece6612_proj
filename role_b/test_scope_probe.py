import tempfile
import unittest
from pathlib import Path
from scope_probe import extension_id_from_origin, witness_for_frame, select_extension, snapshot_hash

class ScopeProbeTests(unittest.TestCase):
    def test_exact_extension_origin(self):
        eid = 'pdmhehfogekmpmdoemhabjpaiadagpgp'
        self.assertEqual(extension_id_from_origin('chrome-extension://' + eid), eid)
        self.assertIsNone(extension_id_from_origin('https://example.com'))

    def test_frame_and_identity(self):
        eid = 'pdmhehfogekmpmdoemhabjpaiadagpgp'
        event = {'timestamp': 't', 'frame_id': 'frame-1', 'extension_id': eid,
                 'world_name': 'Student Beans', 'is_default': False}
        self.assertEqual(len(witness_for_frame([event], eid, 'frame-1')), 1)
        self.assertEqual(witness_for_frame([event], eid, 'frame-2'), [])

    def test_inventory_version_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            good = base / 'good'
            good.mkdir()
            (good / 'manifest.json').write_text('{}')
            inv = base / 'inventory.csv'
            inv.write_text('slug,status,original_id,version,path\n'
                           f'student_beans,FOUND,pdmhehfogekmpmdoemhabjpaiadagpgp,3.5.3,{good}\n')
            source, record = select_extension(inv, 'student_beans')
            self.assertEqual(source, good)
            self.assertEqual(record['version'], '3.5.3')

    def test_hash_changes_with_content(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'a'
            p.mkdir()
            f = p / 'manifest.json'
            f.write_text('{}')
            before, count = snapshot_hash(p)
            f.write_text('{"x":1}')
            after, _ = snapshot_hash(p)
            self.assertEqual(count, 1)
            self.assertNotEqual(before, after)

if __name__ == '__main__':
    unittest.main()
