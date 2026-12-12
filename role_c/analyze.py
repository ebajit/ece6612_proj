import argparse, base64, json
from pathlib import Path
from urllib.parse import quote, quote_plus

def analyze(records, canaries):
    if canaries.get('synthetic_only') is not True:
        raise ValueError('Synthetic canaries only')
    values = canaries['values']
    if isinstance(values, list):
        values = {v['type']: v for v in values}
    results = []
    for row in records:
        fields = [('url', row['url'].encode())]
        fields += [('header', (k+': '+v).encode()) for k,v in row['headers']]
        if row['body_b64'] is not None:
            fields.append(('body', base64.b64decode(row['body_b64'], validate=True)))
        for name, item in values.items():
            value = item['value']
            if not value: raise ValueError('Empty canary')
            variants = {'plaintext':value, 'url_encoded':quote(value,safe=''),
                        'form_encoded':quote_plus(value,safe=''),
                        'json_escaped':json.dumps(value,ensure_ascii=True)[1:-1],
                        'base64':base64.b64encode(value.encode()).decode()}
            for field, data in fields:
                seen = set()
                for method, variant in variants.items():
                    if variant in seen: continue
                    seen.add(variant)
                    if variant.encode() in data:
                        results.append(dict(capture_id=row['capture_id'], timestamp_utc=row['timestamp_utc'],
                            destination='local' if row['host'] in ('127.0.0.1','localhost','::1') else 'non-loopback',
                            canary=name, field=field, matching_method=method,
                            run_unique=item.get('run_unique', None), status=row['status'],
                            attribution='unknown'))
    return {'run_id':canaries['run_id'], 'request_count':len(records), 'matches':results,
            'incomplete_records':sum(bool(r.get('error') or r.get('flow_error') or r['body_b64'] is None) for r in records),
            'coverage':'unverified; capture ID must be independently associated with run'}

def main():
    p=argparse.ArgumentParser(); p.add_argument('capture'); p.add_argument('canaries'); p.add_argument('output'); a=p.parse_args()
    records=[json.loads(line) for line in Path(a.capture).read_text(encoding='utf-8').splitlines() if line.strip()]
    report=analyze(records,json.loads(Path(a.canaries).read_text(encoding='utf-8')))
    Path(a.output).write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(f"Requests: {len(records)}; match occurrences: {len(report['matches'])}")
if __name__=='__main__': main()
