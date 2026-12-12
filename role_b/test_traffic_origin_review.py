import json
import tempfile
import unittest
from pathlib import Path
from traffic_origin_review import analyze_run, extract_batch, select_latest, COHORT


class OriginReviewTests(unittest.TestCase):
    def test_request_hints_and_host_breakdown(self):
        meta = {'run_id':'x', 'condition':'first_launch_idle', 'request_count':4, 'external_request_count':3}
        events = [
            {'event':'request','scheme':'https','host':'example.com','frame_hint':'external_page'},
            {'event':'request','scheme':'https','host':'example.com','frame_hint':'frame_unavailable_or_worker'},
            {'event':'request','scheme':'https','host':'other.test','frame_hint':'extension_frame'},
            {'event':'request','scheme':'http','host':'127.0.0.1','frame_hint':'local_storefront'},
            {'event':'page_created', 'origin':'https://example.com'},
        ]
        r = analyze_run(meta, events)
        self.assertEqual(r['external_requests'],3)
        self.assertEqual(r['by_frame_hint']['external_page'],1)
        self.assertEqual(r['by_frame_hint']['frame_unavailable_or_worker'],1)
        self.assertEqual(r['page_origins_observed_in_events'], ['https://example.com'])
        self.assertTrue(r['event_request_count_matches_meta'])
        self.assertTrue(r['event_external_count_matches_meta'])

    def test_no_canary_paths_or_payloads_exported(self):
        meta={'run_id':'x','condition':'initialized_idle','request_count':1,'external_request_count':1}
        events=[{'event':'request','scheme':'https','host':'example.com','frame_hint':'external_page',
                 'url':'https://example.com/private?customer=secret'}]
        r=analyze_run(meta,events)
        self.assertNotIn('secret',json.dumps(r))
        self.assertNotIn('url',r['top_hosts'][0])

    def test_select_latest_valid_and_match_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name,ext,valid in [('repeated_lifecycle_20261201_a','honey',3),
                                   ('repeated_lifecycle_20261202_b','honey',0),
                                   ('repeated_lifecycle_20261203_c','rakuten',3)]:
                p=root/'results'/'repeated_lifecycle'/name
                p.mkdir(parents=True)
                (p/'summary.json').write_text(json.dumps({'batch':{'extension':ext},
                                              'summary':{'valid_repetitions':valid}}))
            self.assertTrue(str(select_latest(root,'honey')).endswith('20261201_a'))
            self.assertTrue(str(select_latest(root,'rakuten')).endswith('20261203_c'))
            self.assertIsNone(select_latest(root,'student_beans'))

    def test_extract_repetition_and_exclude_inconclusive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            batch=root/'repeated_lifecycle_20261202_demo'; batch.mkdir()
            reps=[]
            for i,status in [(1,'DESCRIPTIVE_ONLY'),(2,'INCONCLUSIVE')]:
                ids={}
                for c in ('first_launch_idle','initialized_idle','initialized_shopping'):
                    run=f'lifecycle_{c}_{i}'
                    ids[c]=run
                    d=batch/f'repetition_{i:02d}'/run;d.mkdir(parents=True)
                    (d/'metadata.json').write_text(json.dumps({'run_id':run,'condition':c,'status':'COMPLETE',
                        'request_count':1,'external_request_count':1,'page_origins':[]}))
                    (d/'events.json').write_text(json.dumps([{'event':'request','scheme':'https',
                        'host':'example.com','frame_hint':'external_page'}]))
                reps.append({'repetition':i,'comparison':{'status':status},'run_ids':ids})
            (batch/'summary.json').write_text(json.dumps({'batch':{'extension':'honey',
                'extension_version':'19.8.0','snapshot_sha256':'abc'},
                'summary':{'valid_repetitions':1},'repetitions':reps}))
            a=extract_batch(batch)
            self.assertEqual(len(a['runs']),6)
            self.assertEqual(a['summary']['first_launch_idle']['n'],1)
            self.assertEqual(a['summary']['first_launch_idle']['external_median'],1)

    def test_cohort_exact(self):
        self.assertEqual(COHORT, ('honey','capital_one','rakuten','retailmenot','student_beans'))

if __name__=='__main__':unittest.main()
