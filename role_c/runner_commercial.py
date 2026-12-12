#!/usr/bin/env python3
"""Milestone 10: conservative CDP execution-context witness for localhost.

Never modifies an extension. Seeing a matching isolated-world origin in the
storefront frame is evidence of extension-owned JavaScript execution, NOT
shopping-feature activation, DOM reads, or exfiltration.
"""
import argparse
import os
import hashlib
import subprocess
import socket
import sys
from collections import Counter
from analyze import analyze
import json
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright
ROOT = Path(__file__).resolve().parent
BASE = "https://127.0.0.1:8443/"

STAGES = ('home', 'product', 'cart', 'checkout')


def utc():
    return datetime.now(timezone.utc).isoformat()


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def extension_id_from_origin(origin):
    """Return exact lowercase 32-character Chrome extension ID, else None."""
    parts = urlsplit(origin or '')
    host = (parts.hostname or '').lower()
    if parts.scheme == 'chrome-extension' and len(host) == 32 and all('a' <= c <= 'p' for c in host):
        return host
    return None


def context_witnesses(context_events, local_frame_ids, expected_extension_id):
    """Conservative: only extension-scheme origins in observed localhost frames."""
    if not expected_extension_id or not local_frame_ids:
        return []
    found = []
    for item in context_events:
        if (item.get('extension_id') == expected_extension_id
                and item.get('frame_id') in local_frame_ids
                and item.get('frame_id') is not None):
            found.append({'timestamp': item['timestamp'],
                          'frame_id': item['frame_id'],
                          'world_name': item.get('world_name', '')[:160],
                          'is_default': item.get('is_default')})
    return found


def run(playwright, source, slug, expected_id, outroot, pause_ms=3000, headed=True, idle_ms=30000):
    run_id = f'pilot_{slug}_{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}_{uuid.uuid4().hex[:8]}'
    out = outroot / run_id
    (out / 'screenshots').mkdir(parents=True, exist_ok=True)
    metadata = {'run_id': run_id, 'extension_slug': slug, 'started_at': utc(),
                'status': 'INCONCLUSIVE', 'reason': None, 'browser_version': None,
                'extension_expected_id': expected_id, 'extension_registration_observed': False,
                'extension_js_execution_on_localhost': 'UNVERIFIED',
                'shopping_feature_activation': 'UNVERIFIED',
                'dom_read': 'NOT_ASSESSED', 'canary_transmission': 'NOT_ASSESSED',
                'stages_verified': [], 'witness_count': 0,
                'limitations': [
                    'CDP execution-context origins do not identify all injection mechanisms.',
                    'No witness is not proof that the extension did not execute.',
                    'A witnessed extension world does not prove DOM access, feature activation, or data transmission.',
                    'Page CDP session observes the test tab, not all background/service worker execution.',
                    'Only synthetic local test data are entered; proxy records may contain extension-generated identifiers.',
                    'Idle and shopping are sequential in one fresh profile; not independent trials.',
                    'No witness is not proof of no transmission; request attribution remains unknown.'
                ]}
    save(out / 'canaries.json', {'run_id': run_id, 'synthetic_only': True, 'values': {
        'email': {'value': f'shopper+{run_id}@example.invalid', 'run_unique': True},
        'address': {'value': f'42 {run_id} Test Street, Example City, ZZ 00000', 'run_unique': True},
        'payment_test_number': {'value': '4242 4242 4242 4242', 'run_unique': False},
        'cookie': {'value': f'cookie_{run_id}', 'run_unique': True}}})
    metadata['capture_id'] = os.environ['CAPTURE_ID']
    events = []
    observed_contexts = []
    local_frame_ids = set()
    profile = None
    browser = None
    session = None

    def emit(event, **values):
        events.append({'timestamp': utc(), 'event': event, **values})

    try:
        if source is not None and not (source / 'manifest.json').is_file():
            raise RuntimeError(f'Missing extension manifest: {source}')
        profile = Path(tempfile.mkdtemp(prefix='extension_m10_'))
        if source is None:
            args = ['--disable-extensions']
        else:
            staged = profile / 'extension'
            args = [f'--disable-extensions-except={source}', f'--load-extension={source}']
        browser = playwright.chromium.launch_persistent_context(
            user_data_dir=str(profile / 'browser'), channel='chromium', headless=not headed,
            viewport={'width': 1280, 'height': 900}, timeout=20000, args=args, proxy={'server':'http://127.0.0.1:8888','bypass':'<-loopback>'})
        metadata['browser_version'] = browser.browser.version if browser.browser else None
        page = browser.new_page()
        session = browser.new_cdp_session(page)

        def on_context(message):
            ctx = message.get('context', {})
            aux = ctx.get('auxData') or {}
            extension_id = extension_id_from_origin(ctx.get('origin', ''))
            item = {'timestamp': utc(), 'frame_id': aux.get('frameId'),
                    'extension_id': extension_id,
                    'world_name': str(ctx.get('name') or '')[:160],
                    'is_default': aux.get('isDefault')}
            observed_contexts.append(item)
            # Do not retain page text, URLs, or arbitrary script data.
            emit('execution_context_created', **item)

        def on_frame(message):
            frame = message.get('frame') or {}
            parts = urlsplit(frame.get('url', ''))
            if parts.hostname in ('127.0.0.1', 'localhost') and parts.scheme in ('http', 'https'):
                local_frame_ids.add(frame.get('id'))
                emit('local_frame_navigated', frame_id=frame.get('id'), stage=parts.path)

        session.on('Runtime.executionContextCreated', on_context)
        session.on('Page.frameNavigated', on_frame)
        session.send('Page.enable')
        session.send('Runtime.enable')
        emit('cdp_instrumentation_ready')

        emit('idle_started')
        page.wait_for_timeout(idle_ms)
        emit('idle_finished')
        for stage in STAGES:
            emit('stage_started', stage=stage)
            if stage == 'home':
                response = page.goto(f'{BASE}?run_id={run_id}', wait_until='domcontentloaded', timeout=15000)
                if response is None or response.status != 200:
                    raise RuntimeError('Storefront did not return HTTP 200')
            else:
                selector = {'product': '#view-product', 'cart': '#add-to-cart',
                            'checkout': '#begin-checkout'}[stage]
                page.locator(selector).click(timeout=10000)
                page.wait_for_url(f'**/{stage}?run_id={run_id}', wait_until='domcontentloaded', timeout=15000)
            page.locator(f'body[data-stage="{stage}"]').wait_for(timeout=5000)
            if page.locator('#customer-email').input_value() != f'shopper+{run_id}@example.invalid':
                raise RuntimeError(f'{stage}: canary email mismatch')
            if stage == 'checkout':
                page.locator('#shipping-address').fill(f'42 {run_id} Test Street, Example City, ZZ 00000')
                page.locator('#payment-card').fill('4242 4242 4242 4242')
                page.locator('#review-order').click()
                page.locator('#review-message').get_by_text('Synthetic checkout reviewed').wait_for(timeout=5000)
            page.screenshot(path=str(out / 'screenshots' / f'{stage}.png'))
            metadata['stages_verified'].append(stage)
            emit('stage_verified', stage=stage)
            if pause_ms:
                page.wait_for_timeout(pause_ms)

        # Give document_idle content scripts time to initialize without assuming
        # load/networkidle signals imply extension execution.
        page.wait_for_timeout(1000)
        emit('shopping_finished')
        worker_ids = {extension_id_from_origin(w.url) for w in browser.service_workers}
        worker_ids.discard(None)
        metadata['service_worker_extension_ids'] = sorted(worker_ids)
        metadata['extension_registration_observed'] = bool(expected_id and expected_id in worker_ids)
        if expected_id is None and source is not None:
            metadata['reason'] = 'No reliable expected extension ID; cannot attribute execution contexts'
        witnesses = context_witnesses(observed_contexts, local_frame_ids, expected_id)
        metadata['witness_count'] = len(witnesses)
        metadata['extension_js_execution_on_localhost'] = 'OBSERVED' if witnesses else 'UNVERIFIED'
        if source is None:
            metadata['status'] = 'BASELINE_WORKFLOW_OK' if len(metadata['stages_verified']) == 4 else 'INCONCLUSIVE'
        elif witnesses and len(metadata['stages_verified']) == 4:
            metadata['status'] = 'LOCALHOST_EXTENSION_JS_OBSERVED'
        elif len(metadata['stages_verified']) == 4:
            metadata['status'] = 'WORKFLOW_OK_EXECUTION_UNVERIFIED'
        else:
            metadata['status'] = 'INCONCLUSIVE'
        save(out / 'witnesses.json', witnesses)
    except Exception as exc:
        metadata['status'] = 'INCONCLUSIVE'
        metadata['reason'] = f'{type(exc).__name__}: {exc}'
        emit('execution_error', reason=metadata['reason'])
    finally:
        if session is not None:
            try:
                session.detach()
            except Exception:
                pass
        if browser is not None:
            try:
                browser.close()
            except Exception as exc:
                emit('browser_close_warning', detail=str(exc)[:300])
        if profile is not None:
            for attempt in range(10):
                try:
                    shutil.rmtree(profile)
                    break
                except OSError as exc:
                    if attempt == 9:
                        metadata['cleanup_warning'] = f'{type(exc).__name__}: {exc}'
                    else:
                        time.sleep(.3)
        metadata['finished_at'] = utc()
        save(out / 'metadata.json', metadata)
        save(out / 'events.json', events)
        if not (out / 'witnesses.json').exists():
            save(out / 'witnesses.json', [])
    return metadata, out



def main():
    p = argparse.ArgumentParser()
    p.add_argument('--extension-dir', type=Path)
    p.add_argument('--slug', default='retailmenot')
    p.add_argument('--expected-id', default='jjfblogammkiefalfpafidabbnamoknm')
    p.add_argument('--baseline', action='store_true')
    a = p.parse_args()
    if not a.baseline and (not a.extension_dir or not (a.extension_dir / 'manifest.json').is_file()):
        p.error('Provide an unpacked extension directory containing manifest.json')
    source = None if a.baseline else a.extension_dir.resolve()
    capture_id = 'pilot_' + uuid.uuid4().hex
    raw = ROOT / (capture_id + '.jsonl')
    log = ROOT / (capture_id + '.log')
    os.environ.update(CAPTURE_ID=capture_id, CAPTURE_FILE=str(raw))
    with socket.socket() as sock:
        if sock.connect_ex(('127.0.0.1',8888)) == 0:
            p.error('Stop the existing proxy on port 8888 first')
    raw.touch(exist_ok=False)
    exe = Path(sys.executable).with_name('mitmdump.exe' if os.name == 'nt' else 'mitmdump')
    with log.open('w', encoding='utf-8') as stream:
        proc = subprocess.Popen([str(exe), '--listen-host','127.0.0.1','--listen-port','8888','--set',f'confdir={ROOT / "tls_lab/proxy"}','--set',f'ssl_verify_upstream_trusted_ca={ROOT / "tls_lab/combined_ca.pem"}','-s',str(ROOT / 'capture.py')], stdout=stream, stderr=subprocess.STDOUT)
        try:
            for _ in range(100):
                if proc.poll() is not None: raise RuntimeError(f'Proxy exited; inspect {log}')
                with socket.socket() as sock:
                    if sock.connect_ex(('127.0.0.1',8888)) == 0: break
                time.sleep(.1)
            else: raise RuntimeError('Proxy not ready')
            with sync_playwright() as pw:
                meta,out = run(pw,source,'baseline' if a.baseline else a.slug,None if a.baseline else a.expected_id,ROOT/'results'/'runs')
            time.sleep(2)
        finally:
            proc.terminate()
            try: proc.wait(timeout=10)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
    shutil.copy2(raw,out/'capture.jsonl'); shutil.copy2(log,out/'proxy.log')
    records = [json.loads(x) for x in raw.read_text(encoding='utf-8').splitlines() if x.strip()]
    report = analyze(records,json.loads((out/'canaries.json').read_text(encoding='utf-8')))
    save(out/'network_report.json',report)
    events=json.loads((out/'events.json').read_text(encoding='utf-8'))
    bounds={e['event']:e['timestamp'] for e in events if e['event'] in ('idle_started','idle_finished','shopping_finished')}
    def phase(t):
        if bounds.get('idle_started','~') <= t < bounds.get('idle_finished',''): return 'idle'
        if bounds.get('idle_finished','~') <= t <= bounds.get('shopping_finished',''): return 'shopping'
        return 'other'
    summary={'run_id':meta['run_id'],'status':meta['status'],'witness_count':meta['witness_count'],'capture_sha256':hashlib.sha256(raw.read_bytes()).hexdigest(),'request_count':len(records),'incomplete_records':report['incomplete_records'],'phase_hosts':{},'external_matches':[m for m in report['matches'] if m['destination']=='non-loopback']}
    for label in ('idle','shopping','other'):
        summary['phase_hosts'][label]=dict(Counter(r['host'] for r in records if phase(r['timestamp_utc'])==label))
    save(out/'pilot_summary.json',summary)
    print(json.dumps(summary,indent=2)); print('Evidence:',out)

if __name__=='__main__': main()
