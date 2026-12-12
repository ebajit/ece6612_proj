"""Three-condition local shopping experiment. Requires Milestone 6 paired_baseline.py.

A: no extension + shopping; B: extension + idle; C: extension + shopping.
Request differences are descriptive and never establish exfiltration or causality.
"""
import argparse
import csv
import json
import shutil
import tempfile
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright
from compatibility import ROOT, preflight, inventory_records
from paired_baseline import run_case, utc, unique_run_id, write_json, LOCAL


def run_idle(playwright, record, evidence_root, idle_seconds):
    run_id = unique_run_id(f"{record['slug']}_idle")
    folder = evidence_root / run_id
    folder.mkdir(parents=True, exist_ok=True)
    events = []
    meta = {
        'run_id': run_id, 'case': 'extension_idle', 'extension_slug': record['slug'],
        'started_at': utc(), 'finished_at': None, 'status': 'INCONCLUSIVE',
        'reason': None, 'browser_version': None, 'isolated_profile': True,
        'extension_load_requested': False, 'extension_registration_observed': False,
        'extension_activation_verified': False, 'service_workers': [],
        'stages_verified': [], 'request_count': 0, 'external_request_hosts': {},
        'idle_seconds': idle_seconds, 'canary_transmission': 'NOT_ASSESSED',
        'interpretation': 'Idle extensions can initialize and contact services. No shopping page was visited.'
    }

    def event(kind, **kwargs):
        events.append({'timestamp': utc(), 'event': kind, **kwargs})

    tmp = None
    context = None
    try:
        if record.get('status') != 'FOUND':
            raise RuntimeError(f"Inventory status {record.get('status')!r}, expected FOUND")
        source = Path(record['path']).resolve()
        if not (source / 'manifest.json').is_file():
            raise RuntimeError(f'Missing source extension manifest: {source}')
        tmp = Path(tempfile.mkdtemp(prefix='tri_idle_extension_'))
        staged = tmp / 'extension'
        shutil.copytree(source, staged)
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=str(tmp / 'browser'), channel='chromium', headless=False,
            viewport={'width': 1280, 'height': 900}, timeout=20000,
            args=[f'--disable-extensions-except={staged}', f'--load-extension={staged}'],
        )
        meta['extension_load_requested'] = True
        meta['browser_version'] = context.browser.version if context.browser else None
        event('browser_launched', browser_version=meta['browser_version'], case='extension_idle')

        def on_request(req):
            url = urlsplit(req.url)
            host = url.hostname.lower() if url.hostname else None
            try:
                frame_url = req.frame.url
                hint = ('extension_frame' if frame_url.startswith('chrome-extension://') else
                        'local_page_frame' if urlsplit(frame_url).hostname in LOCAL else 'other_frame')
            except Exception:
                hint = 'frame_unavailable'
            event('request_metadata', phase='idle', scheme=url.scheme.lower(), host=host,
                  method=req.method, resource_type=req.resource_type, frame_hint=hint,
                  url=req.url if host in LOCAL else None)

        context.on('request', on_request)
        context.on('serviceworker', lambda worker: event('service_worker_seen', url=worker.url))
        # No local test-site navigation, mouse actions, or checkout data in this condition.
        event('idle_started', duration_seconds=idle_seconds, initial_page_urls=[p.url for p in context.pages])
        idle_page = context.new_page()  # about:blank; keeps Playwright's event loop processing requests
        idle_page.wait_for_timeout(idle_seconds * 1000)
        event('idle_finished', page_urls=[p.url for p in context.pages])
        workers = sorted({w.url for w in context.service_workers if w.url.startswith('chrome-extension://')})
        meta['service_workers'] = workers
        meta['extension_registration_observed'] = bool(workers)
        if workers:
            meta['status'] = 'IDLE_REGISTRATION_OBSERVED'
            meta['reason'] = 'Extension service worker observed during idle window; page activation not tested.'
        else:
            meta['reason'] = 'No extension service worker observed during idle; registration unverified.'
        event('run_completed', status=meta['status'])
    except Exception as exc:
        meta['status'] = 'INCONCLUSIVE'
        meta['reason'] = f'{type(exc).__name__}: {exc}'
        event('execution_error', message=meta['reason'])
    finally:
        if context is not None:
            try:
                context.close()
            except Exception as exc:
                event('browser_close_warning', message=str(exc))
        reqs = [e for e in events if e['event'] == 'request_metadata']
        hosts = Counter(e['host'] for e in reqs if e['scheme'] in ('http', 'https') and
                        e['host'] and e['host'] not in LOCAL)
        meta['request_count'] = len(reqs)
        meta['external_request_hosts'] = dict(sorted(hosts.items()))
        if tmp is not None:
            for attempt in range(10):
                try:
                    shutil.rmtree(tmp)
                    break
                except OSError as exc:
                    if attempt == 9:
                        meta['cleanup_warning'] = str(exc)
                    else:
                        time.sleep(0.3)
        meta['finished_at'] = utc()
        write_json(folder / 'metadata.json', meta)
        write_json(folder / 'events.json', events)
    return meta, folder


def compare_three(baseline, idle, shopping):
    a = Counter(baseline['external_request_hosts'])
    b = Counter(idle['external_request_hosts'])
    c = Counter(shopping['external_request_hosts'])
    rows = []
    for host in sorted(a.keys() | b.keys() | c.keys()):
        rows.append({
            'host': host,
            'baseline_shopping': a[host], 'extension_idle': b[host],
            'extension_shopping': c[host],
            'shopping_minus_idle': c[host] - b[host],
            'classification': ('observed_idle_and_shopping' if b[host] and c[host] else
                               'observed_only_during_extension_shopping' if c[host] else
                               'observed_only_during_extension_idle' if b[host] else
                               'observed_only_in_baseline'),
        })
    comparable = (baseline['status'] == 'BASELINE_WORKFLOW_OK' and
                  idle['status'] == 'IDLE_REGISTRATION_OBSERVED' and
                  shopping['status'] == 'WORKFLOW_OK_ACTIVATION_UNVERIFIED')
    return {
        'comparison_status': 'DESCRIPTIVE_ONLY' if comparable else 'INCONCLUSIVE',
        'extension_slug': shopping.get('extension_slug'),
        'runs': {'baseline_shopping': baseline['run_id'],
                 'extension_idle': idle['run_id'],
                 'extension_shopping': shopping['run_id']},
        'counts': {
            label: {'all_requests': meta['request_count'],
                    'external_requests': sum(meta['external_request_hosts'].values()),
                    'external_hosts': len(meta['external_request_hosts'])}
            for label, meta in [('baseline_shopping', baseline),
                                ('extension_idle', idle),
                                ('extension_shopping', shopping)]
        },
        'hosts': rows,
        'limitations': [
            'These are three sequential runs with fresh profiles, not randomized repetitions.',
            'Idle duration and workflow duration differ; request counts are not normalized rates.',
            'An extension may open pages or make background requests during the idle period.',
            'Request source/initiator is not conclusively attributed by a browser-context event.',
            'Host occurrence during shopping does not mean a shopping action caused it.',
            'Only external hostnames and request metadata were captured, not external URLs, headers, or bodies.',
            'Canary exfiltration was NOT ASSESSED.',
            'Localhost may not activate any shopping functionality of a commercial extension.',
        ],
    }


def write_report(folder, result):
    folder.mkdir(parents=True, exist_ok=False)
    write_json(folder / 'comparison.json', result)
    fields = ['host', 'baseline_shopping', 'extension_idle', 'extension_shopping',
              'shopping_minus_idle', 'classification']
    with (folder / 'host_comparison.csv').open('w', encoding='utf-8', newline='') as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        writer.writerows(result['hosts'])
    lines = [f"# Three-condition comparison — {result['extension_slug']}", '',
             f"Status: **{result['comparison_status']}** (descriptive, not a security finding)", '',
             '| Condition | Run ID | All requests | External requests | Hosts |',
             '|---|---|---:|---:|---:|']
    for label, run_id in result['runs'].items():
        count = result['counts'][label]
        lines.append(f"| {label} | `{run_id}` | {count['all_requests']} | {count['external_requests']} | {count['external_hosts']} |")
    lines += ['', '## External host observations', '',
              '| Host | Baseline shopping | Extension idle | Extension shopping | Shopping − idle |',
              '|---|---:|---:|---:|---:|']
    for row in result['hosts']:
        lines.append(f"| {row['host']} | {row['baseline_shopping']} | {row['extension_idle']} | {row['extension_shopping']} | {row['shopping_minus_idle']:+d} |")
    lines += ['', '## Limitations', ''] + [f'- {v}' for v in result['limitations']]
    (folder / 'comparison.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description='Compare baseline shopping, extension idle, and extension shopping')
    parser.add_argument('--extension', default='retailmenot')
    parser.add_argument('--inventory', type=Path, default=ROOT / 'results' / 'inventory.csv')
    parser.add_argument('--idle-seconds', type=float, default=8.0)
    parser.add_argument('--pause-ms', type=int, default=400)
    args = parser.parse_args()
    if not 1 <= args.idle_seconds <= 120:
        parser.error('--idle-seconds must be between 1 and 120')
    if not 0 <= args.pause_ms <= 30000:
        parser.error('--pause-ms must be between 0 and 30000')
    preflight()
    records = [r for r in inventory_records(args.inventory) if r.get('slug') == args.extension and r.get('status') == 'FOUND']
    if not records:
        parser.error(f'No FOUND inventory row for {args.extension!r}')
    root = ROOT / 'results' / 'three_condition'
    root.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        baseline, baseline_folder = run_case(playwright, 'baseline', None, root, args.pause_ms)
        print(f"BASELINE SHOPPING: {baseline['status']} | stages={len(baseline['stages_verified'])}/4 | requests={baseline['request_count']}")
        print('  Evidence:', baseline_folder)
        if baseline['status'] != 'BASELINE_WORKFLOW_OK':
            print('Baseline inconclusive; other conditions not run.')
            return 2
        idle, idle_folder = run_idle(playwright, records[-1], root, args.idle_seconds)
        print(f"EXTENSION IDLE: {idle['status']} | requests={idle['request_count']}")
        print('  Evidence:', idle_folder)
        shopping, shopping_folder = run_case(playwright, args.extension, records[-1], root, args.pause_ms)
        print(f"EXTENSION SHOPPING: {shopping['status']} | stages={len(shopping['stages_verified'])}/4 | requests={shopping['request_count']}")
        print('  Evidence:', shopping_folder)
    result = compare_three(baseline, idle, shopping)
    report_folder = root / f"comparison_{args.extension}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
    write_report(report_folder, result)
    print(f"COMPARISON: {result['comparison_status']}")
    print('  Report:', report_folder / 'comparison.md')
    print('Canary transmission NOT_ASSESSED; differences do not establish extension origin or causation.')
    return 0 if result['comparison_status'] == 'DESCRIPTIVE_ONLY' else 2


if __name__ == '__main__':
    raise SystemExit(main())
