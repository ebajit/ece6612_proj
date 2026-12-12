import unittest, base64
from analyze import analyze
class Tests(unittest.TestCase):
    def test_matching(self):
        v='shopper+test@example.invalid'
        c={'run_id':'test','synthetic_only':True,'values':{'email':{'value':v,'run_unique':True}}}
        def row(body): return dict(capture_id='test',timestamp_utc='2026-12-02T00:00:00+00:00',host='127.0.0.1',url='http://127.0.0.1/collect',headers=[],body_b64=base64.b64encode(body.encode()).decode(),status=204)
        for body,method in [(v,'plaintext'),('shopper%2Btest%40example.invalid','url_encoded'),(base64.b64encode(v.encode()).decode(),'base64')]:
            self.assertEqual(analyze([row(body)],c)['matches'][0]['matching_method'],method)
        self.assertEqual(analyze([row('unrelated')],c)['matches'],[])
        c['values']['email']['value']=''
        with self.assertRaises(ValueError): analyze([row('x')],c)
if __name__=='__main__': unittest.main()
