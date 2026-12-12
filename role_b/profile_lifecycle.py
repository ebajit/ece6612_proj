#!/usr/bin/env python3
"""Three-condition Chrome extension lifecycle probe (metadata only).

Conditions: first-launch idle, restart idle, restart shopping. An initialized
profile is started once, closed, and then launched a second time using the
same browser user-data directory. Separate profiles per condition.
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

ROOT = Path(__file__).resolve().parent
LOCAL = {'127.0.0.1', 'localhost'}
BASE = 'http://127.0.0.1:8765/'
STAGES = ('home', 'product', 'cart', 'checkout')


def utc():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, content):
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def host_from_url(url):
    try:
        parts = urlsplit(url)
        return (parts.scheme.lower(), (parts.hostname or '').lower())
    except (ValueError, TypeError):
        return ('', '')


def safe_origin(url):
    """Retain origin only: no query strings, credentials or arbitrary paths."""
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ('http', 'https', 'chrome-extension'):
            return parsed.scheme + ':' if parsed.scheme else 'unknown'
        if not parsed.hostname:
            return 'unknown'
        return f'{parsed.scheme}://{parsed.hostname}' + (f':{parsed.port}' if parsed.port else '')
    except (ValueError, TypeError):
        return 'unknown'


def request_hint(request):
    try:
        url = request.frame.url
    except Exception:
        return 'frame_unavailable_or_worker'
    scheme, host = host_from_url(url)
    if scheme == 'chrome-extension':
        return 'extension_frame'
    if host in LOCAL and scheme in ('http', 'https'):
        return 'local_storefront'
    if scheme in ('http', 'https'):
        return 'external_page'
    return 'browser_or_blank'


def host_counts(events):
    return Counter(e['host'] for e in events if e.get('event') == 'request'
                   and e.get('scheme') in ('http', 'https')
                   and e.get('host') and e['host'] not in LOCAL)


def summarize(meta, events):
    requests = [e for e in events if e.get('event') == 'request']
    counts = host_counts(events)
    meta['request_count'] = len(requests)
    meta['external_request_count'] = sum(counts.values())
    meta['external_host_count'] = len(counts)
    meta['external_hosts'] = dict(sorted(counts.items()))
    meta['request_hints'] = dict(sorted(Counter(e.get('frame_hint', 'unknown') for e in requests).items()))
    return meta


def compare(cases):
    ids = {case: data['run_id'] for case, data in cases.items()}
    required = {'first_launch_idle', 'initialized_idle', 'initialized_shopping'}
    complete = (set(cases) == required and
                all(data.get('status') == 'COMPLETE' for data in cases.values()) and
                all(data.get('extension_registration_observed') for data in cases.values()) and
                cases['initialized_shopping'].get('stages_verified') == list(STAGES))
    durations = [data.get('observation_seconds', 0) for data in cases.values()]
    comparable = complete and max(durations) - min(durations) < 0.3
    hosts = sorted(set().union(*(set(data.get('external_hosts', {})) for data in cases.values())))
    result = {'status': 'DESCRIPTIVE_ONLY' if comparable else 'INCONCLUSIVE',
              'run_ids': ids, 'conditions': {}, 'hosts': [],
              'limitations': [
                  'Three sequential non-randomized runs; request differences are not causal attribution.',
                  'Fresh-launch traffic before event listeners attached can be missed.',
                  'Initialization is a single warmup launch; onboarding completion is not guaranteed.',
                  'Separate initialized profiles are prepared using the same procedure, not cloned identical state.',
                  'Equal observation durations do not imply equal browser/extension readiness.',
                  'Request frame hints cannot definitively attribute service worker or extension initiators.',
                  'Only network request metadata/hostnames are retained; bodies and canary transmission NOT_ASSESSED.',
                  'The localhost storefront may not trigger the extension\'s merchant-specific functionality.'
              ]}
    for key, data in cases.items():
        result['conditions'][key] = {k: data.get(k) for k in ('run_id','status','reason','warmup_status',
            'observation_seconds','request_count','external_request_count','external_host_count',
            'extension_registration_observed','stages_verified','page_origins','request_hints')}
    for host in hosts:
        a = cases['first_launch_idle']['external_hosts'].get(host, 0)
        b = cases['initialized_idle']['external_hosts'].get(host, 0)
        c = cases['initialized_shopping']['external_hosts'].get(host, 0)
        result['hosts'].append({'host': host, 'first_launch_idle': a,
                 'initialized_idle': b, 'initialized_shopping': c,
                 'initialized_shopping_minus_idle': c-b})
    return result


def launch(playwright, folder, source, headed):
    return playwright.chromium.launch_persistent_context(
        user_data_dir=str(folder), channel='chromium', headless=not headed,
        viewport={'width': 1280, 'height': 900}, timeout=30000,
        args=[f'--disable-extensions-except={source}', f'--load-extension={source}'])


def register_observers(context, events, emit):
    def on_request(req):
        scheme, host = host_from_url(req.url)
        emit('request', scheme=scheme, host=host, method=req.method,
             resource_type=req.resource_type, frame_hint=request_hint(req))

    def attach_page(page):
        emit('page_created', origin=safe_origin(page.url))
        page.on('framenavigated', lambda frame: emit('page_frame_navigated',
            origin=safe_origin(frame.url)) if frame == page.main_frame else None)

    context.on('request', on_request)
    context.on('page', attach_page)
    for page in context.pages:
        attach_page(page)


def run_case(playwright, source, extension_id, label, output, seconds, pause_ms, headed):
    run_id = f'lifecycle_{label}_{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}_{uuid.uuid4().hex[:8]}'
    out = output / run_id
    (out / 'screenshots').mkdir(parents=True, exist_ok=False)
    meta = {'run_id': run_id, 'condition': label, 'status': 'INCONCLUSIVE',
            'started_at': utc(), 'extension_expected_id': extension_id,
            'extension_registration_observed': False, 'stages_verified': [],
            'warmup_status': 'NOT_APPLICABLE' if label == 'first_launch_idle' else 'NOT_STARTED',
            'canary_transmission': 'NOT_ASSESSED', 'reason': None}
    events = []
    def emit(event, **values):
        events.append({'timestamp': utc(), 'event': event, **values})

    ctx = None
    tmp = Path(tempfile.mkdtemp(prefix='chrome_lifecycle_'))
    data_dir = tmp / 'browser_profile'
    try:
        if label != 'first_launch_idle':
            # Warm up the profile once. Never browse the synthetic store during warmup.
            warm = launch(playwright, data_dir, source, headed)
            try:
                meta['warmup_browser_version'] = warm.browser.version if warm.browser else None
                page = warm.new_page()
                page.wait_for_timeout(3000)
                meta['warmup_page_origins'] = sorted(set(safe_origin(p.url) for p in warm.pages))
                meta['warmup_status'] = 'COMPLETE'
            finally:
                warm.close()
            time.sleep(.5)
        ctx = launch(playwright, data_dir, source, headed)
        meta['browser_version'] = ctx.browser.version if ctx.browser else None
        register_observers(ctx, events, emit)
        expected_sw_url = 'chrome-extension://' + extension_id.lower() + '/'
        observed_worker_urls = {w.url for w in ctx.service_workers if w.url.startswith(expected_sw_url)}

        def on_worker(worker):
            if worker.url.startswith(expected_sw_url):
                observed_worker_urls.add(worker.url)
                emit('extension_service_worker_seen')

        ctx.on('serviceworker', on_worker)
        # The observation interval begins after Playwright listeners are attached.
        started = time.monotonic()
        emit('observation_started', condition=label)
        if label == 'initialized_shopping':
            page = ctx.new_page()
            for stage in STAGES:
                emit('stage_started', stage=stage)
                if stage == 'home':
                    response = page.goto(f'{BASE}?run_id={run_id}', wait_until='domcontentloaded', timeout=12000)
                    if response is None or response.status != 200:
                        raise RuntimeError('Homepage HTTP status not 200')
                else:
                    selector = {'product':'#view-product','cart':'#add-to-cart',
                                'checkout':'#begin-checkout'}[stage]
                    page.locator(selector).click(timeout=10000)
                    page.wait_for_url(f'**/{stage}?run_id={run_id}', wait_until='domcontentloaded', timeout=12000)
                page.locator(f'body[data-stage="{stage}"]').wait_for(timeout=5000)
                if page.locator('#customer-email').input_value() != f'shopper+{run_id}@example.invalid':
                    raise RuntimeError(f'{stage}: synthetic email mismatch')
                if stage == 'checkout':
                    page.locator('#shipping-address').fill(f'42 {run_id} Test Street, Example City, ZZ 00000')
                    page.locator('#payment-card').fill('4242 4242 4242 4242')
                    page.locator('#review-order').click()
                    page.locator('#review-message').get_by_text('Synthetic checkout reviewed').wait_for(timeout=5000)
                page.screenshot(path=str(out / 'screenshots' / f'{stage}.png'))
                meta['stages_verified'].append(stage)
                emit('stage_verified', stage=stage)
                if pause_ms:
                    page.wait_for_timeout(pause_ms)
        else:
            page = ctx.new_page()
        remaining = seconds - (time.monotonic() - started)
        if remaining > 0:
            page.wait_for_timeout(int(remaining * 1000))
        meta['observation_seconds'] = round(time.monotonic() - started, 3)
        observed_worker_urls.update(w.url for w in ctx.service_workers if w.url.startswith(expected_sw_url))
        meta['extension_registration_observed'] = bool(observed_worker_urls)
        meta['observed_service_worker_count'] = len(observed_worker_urls)
        meta['page_origins'] = sorted(set(safe_origin(p.url) for p in ctx.pages))
        meta['status'] = ('COMPLETE' if meta['observation_seconds'] <= seconds + .3
                          and (label != 'initialized_shopping' or meta['stages_verified'] == list(STAGES))
                          and meta['extension_registration_observed'] else 'INCONCLUSIVE')
        if meta['status'] == 'INCONCLUSIVE':
            meta['reason'] = 'Missing registration, incomplete workflow or observation window overrun'
        emit('observation_finished', condition=label)
    except Exception as exc:
        meta['reason'] = f'{type(exc).__name__}: {exc}'
        emit('run_error', reason=meta['reason'][:400])
    finally:
        if ctx is not None:
            try:
                ctx.close()
            except Exception as exc:
                meta['close_warning'] = f'{type(exc).__name__}: {exc}'
        for i in range(10):
            try:
                shutil.rmtree(tmp)
                break
            except OSError as exc:
                if i == 9:
                    meta['cleanup_warning'] = f'{type(exc).__name__}: {exc}'
                time.sleep(.25)
        meta['finished_at'] = utc()
        summarize(meta, events)
        write_json(out / 'metadata.json', meta)
        write_json(out / 'events.json', events)
    return meta, out


def write_report(out, result):
    write_json(out / 'comparison.json', result)
    with (out / 'host_comparison.csv').open('w', newline='', encoding='utf-8') as file:
        writer = csv.DictWriter(file, fieldnames=['host', 'first_launch_idle',
            'initialized_idle', 'initialized_shopping', 'initialized_shopping_minus_idle'])
        writer.writeheader()
        writer.writerows(result['hosts'])
    lines = ['# Extension profile lifecycle experiment', '',
             '**Status:** ' + result['status'], '',
             '| Condition | Window (s) | Requests | External requests | Hosts | Registered | Stages |',
             '|---|---:|---:|---:|---:|---|---|']
    for key in ('first_launch_idle', 'initialized_idle', 'initialized_shopping'):
        m = result['conditions'][key]
        lines.append(f"| {key} | {m.get('observation_seconds')} | {m.get('request_count')} | {m.get('external_request_count')} | {m.get('external_host_count')} | {m.get('extension_registration_observed')} | {len(m.get('stages_verified') or [])}/4 |")
    lines.extend(['', '## Host comparison', '',
        '| Host | First-launch idle | Initialized idle | Initialized shopping | Shopping - idle |',
        '|---|---:|---:|---:|---:|'])
    for row in result['hosts']:
        lines.append(f"| {row['host']} | {row['first_launch_idle']} | {row['initialized_idle']} | {row['initialized_shopping']} | {row['initialized_shopping_minus_idle']:+d} |")
    lines.extend(['', '## Interpretation limits', ''])
    lines.extend('- ' + note for note in result['limitations'])
    (out / 'comparison.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Compare extension first launch, initialized idle, and initialized shopping')
    parser.add_argument('--extension', default='retailmenot')
    parser.add_argument('--inventory', type=Path, default=ROOT / 'results' / 'inventory.csv')
    parser.add_argument('--window-seconds', type=float, default=20.0)
    parser.add_argument('--pause-ms', type=int, default=400)
    parser.add_argument('--headless', action='store_true')
    args = parser.parse_args(argv)
    if not 8 <= args.window_seconds <= 120:
        parser.error('--window-seconds must be 8–120')
    if not 0 <= args.pause_ms <= 5000:
        parser.error('--pause-ms must be 0–5000')
    from compatibility import inventory_records, preflight
    from batch_activation import choose_record, snapshot_extension
    from playwright.sync_api import sync_playwright
    preflight()
    records = inventory_records(args.inventory)
    try:
        record = choose_record(records, args.extension)
    except ValueError as exc:
        parser.error(str(exc))
    batch = 'lifecycle_' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid.uuid4().hex[:8]
    out = ROOT / 'results' / 'profile_lifecycle' / batch
    out.mkdir(parents=True, exist_ok=False)
    # Snapshot once, keep the same extension files across all three conditions.
    source_root = out / 'snapshot'
    source_root.mkdir()
    source, info = snapshot_extension(record, source_root)
    write_json(out / 'snapshot_info.json', info)
    print(f"{args.extension.upper()}: pinned version={info['extension_version']} hash={info['snapshot_sha256'][:12]}...", flush=True)
    cases = {}
    with sync_playwright() as p:
        for label in ('first_launch_idle', 'initialized_idle', 'initialized_shopping'):
            meta, folder = run_case(p, source, record['original_id'], label, out, args.window_seconds,
                                     args.pause_ms, not args.headless)
            meta['extension_version'] = info['extension_version']
            meta['snapshot_sha256'] = info['snapshot_sha256']
            write_json(folder / 'metadata.json', meta)
            cases[label] = meta
            print(f"{label.upper()}: {meta['status']} | external={meta['external_request_count']} | hosts={meta['external_host_count']} | stages={len(meta['stages_verified'])}/4 | window={meta.get('observation_seconds')}", flush=True)
            if meta.get('reason'):
                print('  Reason:', meta['reason'], flush=True)
    comparison = compare(cases)
    report = out / 'comparison'
    report.mkdir()
    write_report(report, comparison)
    print('COMPARISON:', comparison['status'])
    print('REPORT:', report / 'comparison.md')
    return 0 if comparison['status'] == 'DESCRIPTIVE_ONLY' else 2


if __name__ == '__main__':
    raise SystemExit(main())
