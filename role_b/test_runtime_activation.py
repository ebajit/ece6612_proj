import unittest
from runtime_activation import extension_id_from_origin, context_witnesses

EXT = 'jjfblogammkiefalfpafidabbnamoknm'

class WitnessTests(unittest.TestCase):
    def test_valid_origin(self):
        self.assertEqual(extension_id_from_origin('chrome-extension://' + EXT + '/'), EXT)
        self.assertIsNone(extension_id_from_origin('https://www.retailmenot.com/'))
        self.assertIsNone(extension_id_from_origin('chrome-extension://invalid/'))

    def test_local_frame_and_exact_identity_required(self):
        events = [
            {'timestamp': 't', 'frame_id': 'main', 'extension_id': EXT, 'world_name': 'isolated'},
            {'timestamp': 't', 'frame_id': 'external', 'extension_id': EXT},
            {'timestamp': 't', 'frame_id': 'main', 'extension_id': 'a'*32},
        ]
        matched = context_witnesses(events, {'main'}, EXT)
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]['frame_id'], 'main')

    def test_empty_or_unknown_is_not_false_negative(self):
        self.assertEqual(context_witnesses([], {'main'}, EXT), [])
        self.assertEqual(context_witnesses([{'frame_id': 'main', 'extension_id': EXT}], {'main'}, None), [])
        self.assertEqual(context_witnesses([{'frame_id': 'main', 'extension_id': EXT}], set(), EXT), [])

if __name__ == '__main__':
    unittest.main()
