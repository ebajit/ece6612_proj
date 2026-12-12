#!/usr/bin/env python3
"""Milestone 10: conservative CDP execution-context witness for localhost.

Never modifies an extension. Seeing a matching isolated-world origin in the
storefront frame is evidence of extension-owned JavaScript execution, NOT
shopping-feature activation, DOM reads, or exfiltration.
"""
import argparse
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
BASE = "http://127.0.0.1:8765/"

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


def run(playwright, source, slug, expected_id, outroot, pause_ms=500, headed=True):
    run_id = f'm10_{slug}_{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}_{uuid.uuid4().hex[:8]}'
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
                    'Only synthetic local test data are used; external payloads are not inspected.'
                ]}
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
            shutil.copytree(source, staged)
            args = [f'--disable-extensions-except={staged}', f'--load-extension={staged}']
        browser = playwright.chromium.launch_persistent_context(
            user_data_dir=str(profile / 'browser'), channel='chromium', headless=not headed,
            viewport={'width': 1280, 'height': 900}, timeout=20000, args=args)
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
    parser = argparse.ArgumentParser(description='CDP witness for extension-owned JS in the local storefront')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--extension', help='Inventory slug, e.g. retailmenot')
    group.add_argument('--baseline', action='store_true', help='No-extension control')
    parser.add_argument('--inventory', type=Path, default=ROOT / 'results' / 'inventory.csv')
    parser.add_argument('--pause-ms', type=int, default=500)
    parser.add_argument('--headless', action='store_true', help='May limit commercial extension behavior')
    args = parser.parse_args()
    if args.pause_ms < 0 or args.pause_ms > 10000:
        parser.error('--pause-ms must be between 0 and 10000')
    try:
        from compatibility import inventory_records, preflight
        preflight()
        source = None
        expected = None
        slug = 'baseline'
        if args.extension:
            records = [r for r in inventory_records(args.inventory) if r.get('slug') == args.extension and r.get('status') == 'FOUND']
            if not records:
                parser.error('Extension not FOUND in inventory; rerun inventory.py')
            record = records[-1]
            source = Path(record['path']).resolve()
            expected = (record.get('original_id') or '').lower() or None
            slug = args.extension
            if not (source / 'manifest.json').is_file():
                parser.error('Inventory extension directory unavailable')
        output = ROOT / 'results' / 'runtime_activation'
        with sync_playwright() as p:
            meta, folder = run(p, source, slug, expected, output, args.pause_ms, not args.headless)
        print(f"{slug.upper()}: {meta['status']} | stages={len(meta['stages_verified'])}/4"
              f" | registration={meta['extension_registration_observed']}"
              f" | localhost_js={meta['extension_js_execution_on_localhost']}"
              f" | witnesses={meta['witness_count']}")
        if meta['reason']:
            print('  Note:', meta['reason'])
        print('  Evidence:', folder)
        print('  Shopping-feature activation UNVERIFIED; canary transmission NOT_ASSESSED.')
    except Exception as exc:
        parser.exit(2, f'{type(exc).__name__}: {exc}\n')


if __name__ == '__main__':
    main()
