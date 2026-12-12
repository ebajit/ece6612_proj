"""Paired no-extension/extension localhost test; metadata-only, conservative attribution."""
import argparse
import csv
import json
import shutil
import tempfile
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright
from compatibility import ROOT, BASE, STAGES, preflight, inventory_records

LOCAL = {'127.0.0.1', 'localhost', '::1'}


def utc():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def unique_run_id(label):
    return f'paired_{label}_{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}_{uuid.uuid4().hex[:8]}'


def run_case(playwright, label, record, root, pause_ms):
    run_id = unique_run_id(label)
    folder = root / run_id
    (folder / 'screenshots').mkdir(parents=True, exist_ok=True)
    email = f'shopper+{run_id}@example.invalid'
    address = f'42 {run_id} Test Street, Example City, ZZ 00000'
    cookie = f'cookie_{run_id}'
    write_json(folder / 'canaries.json', {'run_id': run_id, 'synthetic_only': True, 'values': [
        {'type': 'email', 'value': email},
        {'type': 'address', 'value': address},
        {'type': 'payment_test_number', 'value': '4242 4242 4242 4242'},
        {'type': 'cookie', 'name': 'harness_canary', 'value': cookie},
    ]})
    events = []
    phase = 'startup_or_unknown'
    meta = {'run_id': run_id, 'case': label, 'extension_slug': record['slug'] if record else None,
            'started_at': utc(), 'finished_at': None, 'status': 'INCONCLUSIVE',
            'reason': None, 'browser_version': None, 'isolated_profile': True,
            'extension_load_requested': False, 'extension_registration_observed': False,
            'extension_activation_verified': False, 'service_workers': [],
            'stages_verified': [], 'request_count': 0, 'external_request_hosts': {},
            'canary_transmission': 'NOT_ASSESSED',
            'interpretation': 'Observed differences are not causal attribution or privacy findings.'}

    def event(kind, **items):
        events.append({'timestamp': utc(), 'event': kind, **items})

    # Both cases use an isolated profile; the baseline has no added extensions.
    tmp = None
    context = None
    try:
        tmp = Path(tempfile.mkdtemp(prefix='paired_extension_harness_'))
        arguments = []
        if record is None:
            # Restrict all extension loading in the baseline; do not use the personal Chrome profile.
            arguments = ['--disable-extensions']
        else:
            if record.get('status') != 'FOUND':
                raise RuntimeError(f"Inventory status {record.get('status')!r}, expected FOUND")
            source = Path(record['path']).resolve()
            if not (source / 'manifest.json').is_file():
                raise RuntimeError(f'Missing source extension manifest: {source}')
            staged = tmp / 'extension'
            shutil.copytree(source, staged)
            arguments = [f'--disable-extensions-except={staged}', f'--load-extension={staged}']
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=str(tmp / 'browser'), channel='chromium', headless=False,
            viewport={'width': 1280, 'height': 900}, timeout=20000, args=arguments,
        )
        meta['browser_version'] = context.browser.version if context.browser else None
        meta['extension_load_requested'] = record is not None
        event('browser_launched', browser_version=meta['browser_version'], case=label)

        def request_seen(req):
            parsed = urlsplit(req.url)
            host = parsed.hostname.lower() if parsed.hostname else None
            # Frame is a contextual hint, NOT a reliable initiator identity.
            try:
                frame_url = req.frame.url
                frame_hint = 'extension_frame' if frame_url.startswith('chrome-extension://') else (
                    'local_page_frame' if urlsplit(frame_url).hostname in LOCAL else 'other_frame')
            except Exception:
                frame_hint = 'frame_unavailable'
            event('request_metadata', phase=phase, scheme=parsed.scheme.lower(), host=host,
                  method=req.method, resource_type=req.resource_type, frame_hint=frame_hint,
                  url=req.url if host in LOCAL else None)

        context.on('request', request_seen)
        context.on('serviceworker', lambda worker: event('service_worker_seen', url=worker.url))
        page = context.new_page()
        page.on('pageerror', lambda err: event('page_error', message=str(err)[:500]))
        for stage in STAGES:
            phase = stage
            if stage == 'home':
                url = f'{BASE}?run_id={run_id}'
                event('navigation_started', stage=stage, url=url)
                resp = page.goto(url, wait_until='domcontentloaded', timeout=15000)
                if not resp or resp.status != 200:
                    raise RuntimeError(f'{stage}: HTTP {resp.status if resp else None}')
            else:
                selector = {'product': '#view-product', 'cart': '#add-to-cart', 'checkout': '#begin-checkout'}[stage]
                event('action_started', stage=stage, selector=selector, action='click')
                page.locator(selector).click(timeout=10000)
                page.wait_for_url(f'**/{stage}?run_id={run_id}', wait_until='domcontentloaded', timeout=15000)
            page.locator(f'body[data-stage="{stage}"]').wait_for(timeout=5000)
            if page.locator('#customer-email').input_value() != email:
                raise RuntimeError(f'{stage}: synthetic email mismatch')
            if stage == 'checkout':
                page.locator('#customer-email').fill(email)
                page.locator('#shipping-address').fill(address)
                page.locator('#payment-card').fill('4242 4242 4242 4242')
                if page.locator('#shipping-address').input_value() != address:
                    raise RuntimeError('checkout: synthetic address mismatch')
                page.locator('#review-order').click()
                page.locator('#review-message').get_by_text('Synthetic checkout reviewed').wait_for(timeout=5000)
                event('checkout_fields_filled', synthetic_only=True)
            cookies = context.cookies([BASE])
            if next((c['value'] for c in cookies if c['name'] == 'harness_canary'), None) != cookie:
                raise RuntimeError(f'{stage}: synthetic cookie mismatch')
            page.screenshot(path=str(folder / 'screenshots' / f'{stage}.png'), full_page=True)
            meta['stages_verified'].append(stage)
            event('stage_verified', stage=stage, url=page.url)
            if pause_ms:
                page.wait_for_timeout(pause_ms)
        phase = 'post_workflow'
        page.wait_for_timeout(750)
        workers = sorted({w.url for w in context.service_workers if w.url.startswith('chrome-extension://')})
        meta['service_workers'] = workers
        meta['extension_registration_observed'] = bool(workers) if record else False
        if record and not workers:
            meta['status'] = 'INCONCLUSIVE'
            meta['reason'] = 'No extension service worker observed; registration unverified.'
        elif record:
            meta['status'] = 'WORKFLOW_OK_ACTIVATION_UNVERIFIED'
            meta['reason'] = 'Service worker observed; content-script or feature activation not verified.'
        else:
            meta['status'] = 'BASELINE_WORKFLOW_OK'
            meta['reason'] = 'Shopping workflow completed with extension loading disabled.'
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
        # Final event list is the only counting source, including close-time requests.
        requests = [e for e in events if e['event'] == 'request_metadata']
        external = Counter(e['host'] for e in requests if e['scheme'] in ('http', 'https') and
                           e['host'] and e['host'] not in LOCAL)
        meta['request_count'] = len(requests)
        meta['external_request_hosts'] = dict(sorted(external.items()))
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
        write_json(folder / 'events.json', events)
        write_json(folder / 'metadata.json', meta)
    return meta, folder


def compare(baseline, extension):
    a = Counter(baseline['external_request_hosts'])
    b = Counter(extension['external_request_hosts'])
    rows = []
    for host in sorted(a.keys() | b.keys()):
        rows.append({'host': host, 'baseline_requests': a[host],
                     'extension_run_requests': b[host], 'difference': b[host] - a[host],
                     'observation': 'extension_run_only' if not a[host] else (
                         'baseline_only' if not b[host] else 'both_runs')})
    comparable = (baseline['status'] == 'BASELINE_WORKFLOW_OK' and
                  extension['status'] == 'WORKFLOW_OK_ACTIVATION_UNVERIFIED')
    return {'baseline_run_id': baseline['run_id'], 'extension_run_id': extension['run_id'],
            'extension_slug': extension['extension_slug'], 'comparison_status':
            'DESCRIPTIVE_ONLY' if comparable else 'INCONCLUSIVE',
            'baseline_requests': baseline['request_count'],
            'extension_requests': extension['request_count'],
            'baseline_external_requests': sum(a.values()),
            'extension_external_requests': sum(b.values()),
            'hosts': rows,
            'limitations': [
                'Paired runs are sequential, not simultaneous; network conditions may vary.',
                'A hostname observed only with an extension is not proof the extension initiated it.',
                'Frame hints are observational, not reliable network initiator attribution.',
                'URL paths, query strings, headers, and bodies for external requests were not captured.',
                'Canary transmission cannot be assessed; requests are not exfiltration findings.',
                'Localhost may not activate the extension shopping features.',
                'Phase tags indicate timing during actions, not causal initiation.',
            ]}


def write_comparison(folder, comparison):
    write_json(folder / 'comparison.json', comparison)
    with (folder / 'host_comparison.csv').open('w', newline='', encoding='utf-8') as file:
        fields = ['host', 'baseline_requests', 'extension_run_requests', 'difference', 'observation']
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(comparison['hosts'])
    lines = [f"# Paired baseline comparison — {comparison['extension_slug']}", '',
             f"Status: **{comparison['comparison_status']}** (not a security verdict)", '',
             f"Baseline: `{comparison['baseline_run_id']}`", '',
             f"Extension run: `{comparison['extension_run_id']}`", '',
             f"All requests: {comparison['baseline_requests']} baseline / {comparison['extension_requests']} extension", '',
             f"External HTTP(S) requests: {comparison['baseline_external_requests']} baseline / {comparison['extension_external_requests']} extension", '',
             '| Host | Baseline | Extension | Difference | Observation |',
             '|---|---:|---:|---:|---|']
    for row in comparison['hosts']:
        lines.append(f"| {row['host']} | {row['baseline_requests']} | {row['extension_run_requests']} | {row['difference']:+d} | {row['observation']} |")
    lines.extend(['', '## Limitations', ''])
    lines.extend(f'- {item}' for item in comparison['limitations'])
    (folder / 'comparison.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description='Compare a no-extension baseline against one commercial extension')
    parser.add_argument('--extension', default='retailmenot', help='Inventory slug, default retailmenot')
    parser.add_argument('--inventory', type=Path, default=ROOT / 'results' / 'inventory.csv')
    parser.add_argument('--pause-ms', type=int, default=400)
    args = parser.parse_args()
    if not 0 <= args.pause_ms <= 30000:
        parser.error('--pause-ms must be 0..30000')
    preflight()
    matches = [r for r in inventory_records(args.inventory) if r.get('slug') == args.extension and r.get('status') == 'FOUND']
    if not matches:
        parser.error(f'No FOUND inventory row for {args.extension!r}; regenerate inventory if needed')
    folder = ROOT / 'results' / 'paired'
    folder.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        baseline, baseline_path = run_case(p, 'baseline', None, folder, args.pause_ms)
        print(f"BASELINE: {baseline['status']} | stages={len(baseline['stages_verified'])}/4 | requests={baseline['request_count']}")
        print('  Evidence:', baseline_path)
        # Do not compare a failed baseline against a seemingly successful extension run.
        if baseline['status'] != 'BASELINE_WORKFLOW_OK':
            print('Baseline failed; no commercial run or comparison generated.')
            return 1
        extension, extension_path = run_case(p, args.extension, matches[-1], folder, args.pause_ms)
        print(f"{args.extension.upper()}: {extension['status']} | stages={len(extension['stages_verified'])}/4 | requests={extension['request_count']}")
        print('  Evidence:', extension_path)
    result = compare(baseline, extension)
    comparison_folder = folder / f"comparison_{args.extension}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
    comparison_folder.mkdir()
    write_comparison(comparison_folder, result)
    print(f"COMPARISON: {result['comparison_status']} | external baseline={result['baseline_external_requests']} extension={result['extension_external_requests']}")
    print('  Reports:', comparison_folder)
    print('Canary transmission NOT_ASSESSED; host differences are not causal attribution.')
    return 0 if result['comparison_status'] == 'DESCRIPTIVE_ONLY' else 2


if __name__ == '__main__':
    raise SystemExit(main())
