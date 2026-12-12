import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from capture_session import assess_control, assess_commercial, latest_added

class TestCaptureSync(unittest.TestCase):
    def test_positive(self):
        m = {'status':'PASS','control':'positive','observed_receiver_events':4,
             'extension_activation_verified': True,'stages_verified':['home','product','cart','checkout']}
        self.assertTrue(assess_control(m, 'positive'))
        m['observed_receiver_events'] = 3
        self.assertFalse(assess_control(m, 'positive'))
    def test_negative(self):
        m = {'status':'PASS','control':'negative','observed_receiver_events':0,
             'extension_activation_verified': True,'stages_verified':['home','product','cart','checkout']}
        self.assertTrue(assess_control(m, 'negative'))
        m['observed_receiver_events'] = 1
        self.assertFalse(assess_control(m, 'negative'))
    def test_commercial_ready(self):
        h = {'handoff_status':'READY_FOR_INDEPENDENT_CAPTURE_CORRELATION',
             'browser_workflow': {'all_stages_verified':True},
             'extension_registration_observed':True}
        self.assertTrue(assess_commercial(h))
        h['browser_workflow']['all_stages_verified'] = False
        self.assertFalse(assess_commercial(h))
    def test_new_directories(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'a').mkdir()
            before = {(root/'a').resolve()}
            (root/'b').mkdir()
            self.assertEqual([p.name for p in latest_added(before, root)], ['b'])

if __name__ == '__main__':
    unittest.main()
