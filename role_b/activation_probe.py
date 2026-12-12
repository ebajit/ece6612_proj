"""Milestone 8: matched-window browser request and page-context observation.

Metadata only. This tool DOES NOT prove commercial extension activation or exfiltration.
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
from compatibility import ROOT, BASE, STAGES, inventory_records, preflight

LOCAL = {'localhost', '127.0.0.1', '::1'}


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def make_id(name):
    return f'm8_{name}_{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}_{uuid.uuid4().hex[:8]}'


def safe_page_url(url):
    """Keep local URLs and extension page paths; redact remote paths and queries."""
    parts = urlsplit(url)
    if parts.scheme in ('http', 'https'):
        return url if parts.hostname in LOCAL else f'{parts.scheme}://{parts.hostname or "unknown"}/[redacted]'
    if parts.scheme == 'chrome-extension':
        return f'chrome-extension://{parts.hostname or "unknown"}/[redacted]'
    return f'{parts.scheme or "unknown"}:[redacted]'


def page_kind(url):
    parts = urlsplit(url)
    if parts.scheme == 'chrome-extension':
        return 'extension_page'
    if parts.hostname in LOCAL:
        return 'local_storefront'
    if parts.scheme in ('http', 'https'):
        return 'external_page'
    return 'browser_or_blank'


def observation(playwright, name, record, output_root, window_seconds, pause_ms):
    """Create one isolated browser run. Observation begins after launch/listeners attach.

    Limitations: early startup requests before listener attachment aren't captured.
    """
    run_id = make_id(name)
    folder = output_root / run_id
    (folder / 'screenshots').mkdir(parents=True)
    events = []
    meta = dict(run_id=run_id, case=name, extension_slug=record['slug'] if record else None,
                status='INCONCLUSIVE', reason=None, started_at=now(), finished_at=None,
                browser_version=None, window_seconds=window_seconds,
                actual_window_seconds=None, stages_verified=[], registration_observed=False,
                extension_activation_verified=False, extension_feature_activation='UNVERIFIED',
                external_request_hosts={}, request_count=0, canary_transmission='NOT_ASSESSED',
                page_kinds_observed=[], pages_observed=0,
                attribution='REQUEST_FRAME_HINTS_ONLY')
    tmp = None
    context = None
    watching = False
    t0 = None
    stage = 'startup_or_idle'
    seen_pages = set()
    first_window_end = None

    def emit(event, **data):
        if not watching and event in ('request_metadata', 'page_created', 'page_navigated', 'page_closed'):
            return
        elapsed = round(time.monotonic() - t0, 3) if t0 is not None else None
        events.append({'timestamp': now(), 'seconds_since_window_start': elapsed, 'event': event, **data})

    def track_page(page):
        key = id(page)
        if key in seen_pages:
            return
        seen_pages.add(key)
        emit('page_created', kind=page_kind(page.url), url=safe_page_url(page.url))

        def navigated(frame):
            try:
                if frame == page.main_frame:
                    emit('page_navigated', kind=page_kind(frame.url), url=safe_page_url(frame.url))
            except Exception:
                pass

        page.on('framenavigated', navigated)
        page.on('close', lambda: emit('page_closed'))
        page.on('pageerror', lambda exc: emit('page_error', message=str(exc)[:400]))

    try:
        if record is not None:
            if record.get('status') != 'FOUND':
                raise RuntimeError('Extension not marked FOUND in inventory')
            source = Path(record['path']).resolve()
            if not (source / 'manifest.json').is_file():
                raise RuntimeError(f'Missing extension manifest at {source}')
        tmp = Path(tempfile.mkdtemp(prefix='m8_extension_'))
        if record is None:
            args = ['--disable-extensions']
        else:
            dest = tmp / 'extension'
            shutil.copytree(source, dest)
            args = [f'--disable-extensions-except={dest}', f'--load-extension={dest}']
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=str(tmp / 'browser'), channel='chromium', headless=False,
            viewport={'width': 1280, 'height': 900}, timeout=20000, args=args)
        meta['browser_version'] = context.browser.version if context.browser else None
        def request_event(req):
            if not watching:
                return
            parsed = urlsplit(req.url)
            try:
                origin = req.frame.url
                hint = page_kind(origin)
            except Exception:
                hint = 'frame_unavailable_or_worker'
            emit('request_metadata', stage=stage, host=(parsed.hostname or '').lower(),
                 scheme=parsed.scheme.lower(), method=req.method,
                 resource_type=req.resource_type, frame_hint=hint)
        context.on('request', request_event)
        context.on('page', track_page)
        # Listen only after launch: browser startup preceding this point is not measured.
        t0 = time.monotonic()
        watching = True
        emit('observation_started', case=name, window_seconds=window_seconds,
             pages_at_start=[{'kind': page_kind(p.url), 'url': safe_page_url(p.url)} for p in context.pages])
        for p in context.pages:
            track_page(p)
        end = t0 + window_seconds
        if name != 'extension_idle':
            # The same synthetic data checks as the working shopping runner.
            page = context.new_page()
            email = f'shopper+{run_id}@example.invalid'
            address = f'42 {run_id} Test Street, Example City, ZZ 00000'
            cookie = f'cookie_{run_id}'
            save(folder / 'canaries.json', {'run_id': run_id, 'synthetic_only': True,
                'email': email, 'address': address,
                'payment_test_number': '4242 4242 4242 4242', 'cookie': cookie})
            for part in STAGES:
                stage = part
                if time.monotonic() >= end:
                    raise RuntimeError(f'Observation window expired before {part}; increase --window-seconds')
                emit('stage_started', stage=part)
                if part == 'home':
                    response = page.goto(f'{BASE}?run_id={run_id}', wait_until='domcontentloaded', timeout=15000)
                    if not response or response.status != 200:
                        raise RuntimeError('Local test site unavailable or returned non-200')
                else:
                    selector = {'product':'#view-product', 'cart':'#add-to-cart', 'checkout':'#begin-checkout'}[part]
                    page.locator(selector).click(timeout=10000)
                    page.wait_for_url(f'**/{part}?run_id={run_id}', wait_until='domcontentloaded', timeout=15000)
                page.locator(f'body[data-stage="{part}"]').wait_for(timeout=5000)
                if page.locator('#customer-email').input_value() != email:
                    raise RuntimeError(f'{part}: synthetic email mismatch')
                if part == 'checkout':
                    page.locator('#customer-email').fill(email)
                    page.locator('#shipping-address').fill(address)
                    page.locator('#payment-card').fill('4242 4242 4242 4242')
                    page.locator('#review-order').click()
                    page.locator('#review-message').get_by_text('Synthetic checkout reviewed').wait_for(timeout=5000)
                if not any(c['name'] == 'harness_canary' and c['value'] == cookie for c in context.cookies([BASE])):
                    raise RuntimeError(f'{part}: synthetic cookie mismatch')
                page.screenshot(path=str(folder / 'screenshots' / f'{part}.png'))
                meta['stages_verified'].append(part)
                emit('stage_verified', stage=part)
                if pause_ms:
                    remaining = end - time.monotonic()
                    if remaining > 0:
                        page.wait_for_timeout(min(pause_ms, int(remaining * 1000)))
            stage = 'post_workflow'
        else:
            # Keep event loop alive while observing extension startup/onboarding.
            page = context.new_page()
        if time.monotonic() > end:
            raise RuntimeError('Workflow exceeded matched observation window; rerun with longer --window-seconds')
        while time.monotonic() < end:
            page.wait_for_timeout(min(200, max(1, int((end - time.monotonic()) * 1000))))
        first_window_end = time.monotonic()
        watching = False
        meta['actual_window_seconds'] = round(first_window_end - t0, 3)
        meta['pages_observed'] = len(seen_pages)
        meta['page_kinds_observed'] = sorted(set(e['kind'] for e in events if e['event'] in ('page_created','page_navigated')))
        workers = sorted({w.url for w in context.service_workers if w.url.startswith('chrome-extension://')})
        meta['registration_observed'] = bool(workers)
        meta['service_workers'] = [safe_page_url(w) for w in workers]
        if name == 'baseline_shopping' and len(meta['stages_verified']) == 4:
            meta['status'] = 'BASELINE_WORKFLOW_OK'
        elif name == 'extension_idle' and workers:
            meta['status'] = 'IDLE_REGISTRATION_OBSERVED'
        elif name == 'extension_shopping' and workers and len(meta['stages_verified']) == 4:
            meta['status'] = 'WORKFLOW_OK_ACTIVATION_UNVERIFIED'
        else:
            meta['reason'] = 'Missing stages or extension registration evidence'
        emit('observation_finished', status=meta['status'])
    except Exception as exc:
        meta['status'] = 'INCONCLUSIVE'
        meta['reason'] = f'{type(exc).__name__}: {exc}'
        emit('execution_error', message=meta['reason'])
    finally:
        watching = False
        if t0 is not None and meta['actual_window_seconds'] is None:
            meta['actual_window_seconds'] = round(time.monotonic()-t0, 3)
        if context is not None:
            try:
                context.close()
            except Exception as exc:
                emit('close_warning', message=str(exc))
        requests = [e for e in events if e['event'] == 'request_metadata']
        meta['request_count'] = len(requests)
        meta['external_request_hosts'] = dict(sorted(Counter(
            e['host'] for e in requests if e['scheme'] in ('http', 'https')
            and e['host'] and e['host'] not in LOCAL).items()))
        meta['request_frame_hints'] = dict(Counter(e['frame_hint'] for e in requests))
        meta['pages_observed'] = len(seen_pages)
        meta['page_kinds_observed'] = sorted(set(e['kind'] for e in events if e['event'] in ('page_created','page_navigated')))
        if tmp:
            for attempt in range(10):
                try:
                    shutil.rmtree(tmp)
                    break
                except OSError as exc:
                    if attempt == 9:
                        meta['cleanup_warning'] = str(exc)
                    time.sleep(.3)
        meta['finished_at'] = now()
        save(folder / 'metadata.json', meta)
        save(folder / 'events.json', events)
    return meta, folder


def compare(runs):
    labels = ('baseline_shopping', 'extension_idle', 'extension_shopping')
    expected = ('BASELINE_WORKFLOW_OK', 'IDLE_REGISTRATION_OBSERVED', 'WORKFLOW_OK_ACTIVATION_UNVERIFIED')
    valid = all(runs[k]['status'] == v for k, v in zip(labels, expected))
    durations = [runs[k].get('actual_window_seconds') for k in labels]
    matched = all(isinstance(x, (float, int)) and abs(x - durations[0]) <= .5 for x in durations)
    hosts = set().union(*(runs[k]['external_request_hosts'] for k in labels))
    rows = []
    for host in sorted(hosts):
        row = {'host': host}
        for k in labels:
            row[k] = runs[k]['external_request_hosts'].get(host, 0)
        rows.append(row)
    return {'status': 'DESCRIPTIVE_ONLY' if valid and matched else 'INCONCLUSIVE',
            'matched_observation_windows': matched,
            'runs': {k: runs[k]['run_id'] for k in labels},
            'conditions': {k: {'status': runs[k]['status'],
                'window_seconds': runs[k].get('actual_window_seconds'),
                'all_requests': runs[k]['request_count'],
                'external_requests': sum(runs[k]['external_request_hosts'].values()),
                'external_hosts': len(runs[k]['external_request_hosts']),
                'frame_hints': runs[k].get('request_frame_hints', {}),
                'page_kinds': runs[k].get('page_kinds_observed', [])} for k in labels},
            'hosts': rows,
            'caveats': [
                'Measurement starts only after Chromium launches and request listeners attach; earlier startup traffic is missing.',
                'Matching elapsed windows does not match extension initialization state or remove sequential-run variability.',
                'Request frame hints are not authoritative initiator attribution; worker/service requests may lack a frame.',
                'Extension pages that open automatically may create external requests independently of the test page.',
                'All evidence is hostname/request metadata only; no external payloads or canary transmission were assessed.',
                'Observed local workflow success does not verify shopping-specific commercial extension activation.',
                'Repeated randomized runs and independent network capture would be needed for stronger conclusions.',
            ]}


def report(folder, result):
    folder.mkdir(parents=True)
    save(folder / 'comparison.json', result)
    with (folder / 'host_comparison.csv').open('w', newline='', encoding='utf-8') as fp:
        columns = ['host', 'baseline_shopping', 'extension_idle', 'extension_shopping']
        writer = csv.DictWriter(fp, fieldnames=columns)
        writer.writeheader()
        writer.writerows(result['hosts'])
    lines = ['# Matched-window activation/context probe', '', f"Status: **{result['status']}**", '',
             '| Condition | Seconds observed | Requests | External requests | External hosts | Page kinds |',
             '|---|---:|---:|---:|---:|---|']
    for name, item in result['conditions'].items():
        lines.append(f"| {name} | {item['window_seconds']} | {item['all_requests']} | {item['external_requests']} | {item['external_hosts']} | {', '.join(item['page_kinds'])} |")
    lines.extend(['', '## External hosts', '', '| Host | Baseline | Idle | Shopping |', '|---|---:|---:|---:|'])
    for row in result['hosts']:
        lines.append(f"| {row['host']} | {row['baseline_shopping']} | {row['extension_idle']} | {row['extension_shopping']} |")
    lines.extend(['', '## Request frame hints', ''])
    for name, item in result['conditions'].items():
        lines.append(f"- **{name}:** {item['frame_hints']}")
    lines.extend(['', '## Limitations', ''])
    lines.extend(f'- {c}' for c in result['caveats'])
    (folder / 'comparison.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--extension', default='retailmenot')
    parser.add_argument('--inventory', type=Path, default=ROOT / 'results' / 'inventory.csv')
    parser.add_argument('--window-seconds', type=float, default=15.0)
    parser.add_argument('--pause-ms', type=int, default=400)
    args = parser.parse_args()
    if not 8 <= args.window_seconds <= 120:
        parser.error('--window-seconds must be 8..120')
    if not 0 <= args.pause_ms <= 30000:
        parser.error('--pause-ms must be 0..30000')
    preflight()
    match = [r for r in inventory_records(args.inventory) if r.get('slug') == args.extension and r.get('status') == 'FOUND']
    if not match:
        parser.error(f'No FOUND inventory row for {args.extension}')
    target = ROOT / 'results' / 'activation_probe'
    target.mkdir(parents=True, exist_ok=True)
    cases = [('baseline_shopping', None), ('extension_idle', match[-1]), ('extension_shopping', match[-1])]
    results = {}
    with sync_playwright() as p:
        for name, record in cases:
            meta, folder = observation(p, name, record, target, args.window_seconds, args.pause_ms)
            results[name] = meta
            print(f"{name.upper()}: {meta['status']} | stages={len(meta['stages_verified'])}/4 | requests={meta['request_count']} | window={meta['actual_window_seconds']}s")
            if meta.get('reason'):
                print('  Reason:', meta['reason'])
            print('  Evidence:', folder)
    result = compare(results)
    output = target / make_id('comparison_' + args.extension)
    report(output, result)
    print(f"COMPARISON: {result['status']} | matched_windows={result['matched_observation_windows']}")
    print('  Report:', output / 'comparison.md')
    print('Extension activation and canary transmission remain UNVERIFIED / NOT_ASSESSED.')
    return 0 if result['status'] == 'DESCRIPTIVE_ONLY' else 2


if __name__ == '__main__':
    raise SystemExit(main())
