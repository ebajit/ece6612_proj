"""Passive localhost compatibility smoke test for installed Chrome extensions.

Does not assert activation, exfiltration, or safety from load success or silence.
Uses only synthetic data in the locally served Milestone 3 shopping flow.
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
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
BASE = 'http://127.0.0.1:8765/'
STAGES = ('home', 'product', 'cart', 'checkout')


def utc():
    return datetime.now(timezone.utc).isoformat()


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def preflight():
    try:
        with urlopen(BASE, timeout=3) as response:
            html = response.read(100000).decode('utf-8', errors='replace')
            if response.status != 200 or 'Security Test Store' not in html:
                raise RuntimeError('Expected Milestone 3 local shopping site on port 8765')
    except (URLError, TimeoutError) as err:
        raise RuntimeError('Start the site first: python test_site/server.py') from err


def inventory_records(path):
    if not path.is_file():
        raise RuntimeError(f'Missing {path}. Run inventory.py on the Chrome profile containing extensions.')
    with path.open('r', newline='', encoding='utf-8-sig') as handle:
        return list(csv.DictReader(handle))


def declared_patterns(manifest):
    scripts = manifest.get('content_scripts', [])
    return sorted({pattern for item in scripts for pattern in item.get('matches', [])})


def host_pattern_relevance(pattern):
    """Advisory only; Chrome match semantics and runtime behavior are richer."""
    if pattern == '<all_urls>':
        return 'possible'
    if pattern.startswith('http://*') or pattern.startswith('*://*'):
        return 'possible'
    if '127.0.0.1' in pattern or 'localhost' in pattern:
        return 'possible'
    return 'not_indicated'


def test_one(playwright, record, output_root, pause_ms):
    slug = record['slug']
    run_id = f'compat_{slug}_{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}_{uuid.uuid4().hex[:8]}'
    output = output_root / run_id
    (output / 'screenshots').mkdir(parents=True, exist_ok=True)
    events = []
    counters = Counter()
    domains = Counter()
    errors = []
    metadata = {
        'run_id': run_id, 'extension_slug': slug, 'extension_name': record.get('name'),
        'original_store_id_from_inventory': record.get('original_id'),
        'started_at': utc(), 'site': BASE, 'status': 'INCONCLUSIVE',
        'reason': None, 'browser_version': None, 'profile_isolated': True,
        'extension_load_requested': False, 'extension_registration_verified': False,
        'extension_activation_verified': False,
        'activation_note': 'No controlled execution marker exists for commercial extensions.',
        'stages_verified': [], 'service_worker_urls_observed': [],
        'network_request_count': 0, 'external_request_hosts': {}, 'page_errors': [],
        'limitations': [
            'Successful browser launch does not prove extension registration or execution.',
            'No extension-specific content-script execution witness is installed.',
            'No canary matches or absence-of-exfiltration claims are made.',
            'Request metadata is not complete browser/network capture; coordinate with Role C.',
            'Localhost may not be a supported merchant website for this extension.',
        ],
    }
    email = f'shopper+{run_id}@example.invalid'
    address = f'42 {run_id} Test Street, Example City, ZZ 00000'
    cookie = f'cookie_{run_id}'
    save(output / 'canaries.json', {'run_id': run_id, 'synthetic_only': True, 'values': [
        {'type': 'email', 'value': email, 'dom_selector': '#customer-email'},
        {'type': 'address', 'value': address, 'dom_selector': '#shipping-address'},
        {'type': 'payment_test_number', 'value': '4242 4242 4242 4242', 'dom_selector': '#payment-card'},
        {'type': 'cookie', 'name': 'harness_canary', 'value': cookie},
    ]})

    def record_event(name, **details):
        events.append({'timestamp': utc(), 'event': name, **details})

    if record.get('status') != 'FOUND':
        metadata['reason'] = f"Inventory status is {record.get('status')!r}; expected FOUND"
        record_event('precondition_failed', reason=metadata['reason'])
        save(output / 'events.json', events)
        save(output / 'metadata.json', metadata)
        return metadata, output
    source = Path(record['path']).resolve()
    if not (source / 'manifest.json').is_file():
        metadata['reason'] = f'Extension files no longer available at {source}; rerun inventory.py'
        record_event('precondition_failed', reason=metadata['reason'])
        save(output / 'events.json', events)
        save(output / 'metadata.json', metadata)
        return metadata, output
    try:
        manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        metadata['reason'] = f'Cannot read manifest: {exc}'
        record_event('precondition_failed', reason=metadata['reason'])
        save(output / 'events.json', events)
        save(output / 'metadata.json', metadata)
        return metadata, output

    patterns = declared_patterns(manifest)
    metadata['manifest'] = {
        'name': manifest.get('name'), 'version': manifest.get('version'),
        'manifest_version': manifest.get('manifest_version'),
        'permissions': manifest.get('permissions', []),
        'host_permissions': manifest.get('host_permissions', []),
        'content_script_matches': patterns,
        'localhost_declared_static_match': any(host_pattern_relevance(p) == 'possible' for p in patterns),
        'note': 'Advisory static indicators only; not a runtime injection or access decision.',
    }
    profile = None
    context = None
    try:
        # Temp directory holds both a staged extension and the separate Chromium user-data directory.
        # Original installed Chrome profile is never launched or modified.
        profile = Path(tempfile.mkdtemp(prefix='extension_compat_'))
        staged = profile / 'staged_extension'
        shutil.copytree(source, staged)
        user_data = profile / 'browser_profile'
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=str(user_data), channel='chromium', headless=False,
            viewport={'width': 1280, 'height': 900}, timeout=15000,
            args=[f'--disable-extensions-except={staged}', f'--load-extension={staged}'],
        )
        metadata['extension_load_requested'] = True
        metadata['browser_version'] = context.browser.version if context.browser else None
        record_event('browser_launched', browser_version=metadata['browser_version'], isolated=True,
                     extension_load_requested=True)
        def on_request(request):
            counters['all'] += 1
            parsed = urlparse(request.url)
            if parsed.scheme in ('http', 'https') and parsed.hostname not in ('127.0.0.1', 'localhost'):
                domains[parsed.hostname or 'unknown'] += 1
            # Synthetic canary URLs may appear locally; keep full URLs only for local requests.
            record_event('request_metadata', method=request.method,
                         url=request.url if parsed.hostname in ('127.0.0.1', 'localhost') else None,
                         host=parsed.hostname, scheme=parsed.scheme,
                         resource_type=request.resource_type)
        context.on('request', on_request)
        context.on('serviceworker', lambda worker: record_event('service_worker_seen', url=worker.url))
        page = context.new_page()
        page.on('pageerror', lambda error: (errors.append(str(error)), record_event('page_error', message=str(error))))
        page.on('console', lambda message: record_event('page_console', level=message.type,
                                                         message=message.text[:1000]))
        for stage in STAGES:
            if stage == 'home':
                url = f'{BASE}?run_id={run_id}'
                record_event('navigation_started', stage=stage, url=url)
                response = page.goto(url, wait_until='domcontentloaded', timeout=15000)
                if not response or response.status != 200:
                    raise RuntimeError(f'{stage}: unexpected HTTP status {response.status if response else None}')
            else:
                selector = {'product': '#view-product', 'cart': '#add-to-cart',
                            'checkout': '#begin-checkout'}[stage]
                record_event('action_started', stage=stage, selector=selector, action='click')
                page.locator(selector).click(timeout=10000)
                page.wait_for_url(f'**/{stage}?run_id={run_id}', wait_until='domcontentloaded', timeout=15000)
            page.locator(f'body[data-stage="{stage}"]').wait_for(timeout=5000)
            if page.locator('#customer-email').input_value() != email:
                raise RuntimeError(f'{stage}: email canary mismatch')
            if stage == 'checkout':
                page.locator('#customer-email').fill(email)
                page.locator('#shipping-address').fill(address)
                page.locator('#payment-card').fill('4242 4242 4242 4242')
                if page.locator('#shipping-address').input_value() != address:
                    raise RuntimeError('checkout: address canary mismatch')
                record_event('checkout_fields_filled', synthetic_only=True,
                             fields=['email', 'shipping_address', 'payment_test_number'])
                page.locator('#review-order').click()
                page.locator('#review-message').get_by_text('Synthetic checkout reviewed').wait_for(timeout=5000)
            stored = next((c['value'] for c in context.cookies([BASE]) if c['name'] == 'harness_canary'), None)
            if stored != cookie:
                raise RuntimeError(f'{stage}: cookie canary mismatch')
            page.screenshot(path=str(output / 'screenshots' / f'{stage}.png'), full_page=True)
            metadata['stages_verified'].append(stage)
            record_event('stage_verified', stage=stage, url=page.url)
            if pause_ms:
                page.wait_for_timeout(pause_ms)
        page.wait_for_timeout(750)
        workers = sorted({w.url for w in context.service_workers if w.url.startswith('chrome-extension://')})
        metadata['service_worker_urls_observed'] = workers
        metadata['extension_registration_verified'] = bool(workers)
        record_event('extension_observations', service_worker_urls=workers,
                     extension_execution_verified=False)
        metadata['status'] = 'WORKFLOW_OK_ACTIVATION_UNVERIFIED'
        metadata['reason'] = 'Local shopping stages passed; commercial extension execution not proven.'
    except Exception as exc:
        metadata['status'] = 'INCONCLUSIVE'
        metadata['reason'] = f'{type(exc).__name__}: {exc}'
        record_event('execution_error', reason=metadata['reason'])
    finally:
        metadata['network_request_count'] = counters['all']
        metadata['external_request_hosts'] = dict(sorted(domains.items()))
        metadata['page_errors'] = errors
        if context is not None:
            try:
                context.close()
            except Exception as exc:
                record_event('browser_close_warning', message=str(exc))
        if profile is not None:
            for attempt in range(10):
                try:
                    shutil.rmtree(profile)
                    break
                except OSError as exc:
                    if attempt == 9:
                        metadata['cleanup_warning'] = f'Could not delete {profile}: {exc}'
                    else:
                        time.sleep(0.3)
        metadata['finished_at'] = utc()
        record_event('run_finished', status=metadata['status'])
        save(output / 'events.json', events)
        save(output / 'metadata.json', metadata)
    return metadata, output


def main():
    parser = argparse.ArgumentParser(description='Passive commercial-extension localhost compatibility test')
    parser.add_argument('--extension', help='Inventory slug, e.g. honey, rakuten, camelizer')
    parser.add_argument('--all', action='store_true', help='Test each FOUND inventory entry')
    parser.add_argument('--inventory', type=Path, default=ROOT / 'results' / 'inventory.csv')
    parser.add_argument('--pause-ms', type=int, default=400, help='Observation time per stage (default: 400ms)')
    args = parser.parse_args()
    if args.all == bool(args.extension):
        parser.error('Choose exactly one of --extension NAME or --all')
    if args.pause_ms < 0 or args.pause_ms > 30000:
        parser.error('--pause-ms must be between 0 and 30000')
    preflight()
    records = inventory_records(args.inventory)
    if args.extension:
        chosen = [r for r in records if r.get('slug') == args.extension]
        if not chosen:
            parser.error(f'Extension slug {args.extension!r} absent from inventory')
        if len(chosen) > 1:
            print(f'Multiple inventory rows for {args.extension}: testing most recent listed row.')
        chosen = chosen[-1:]
    else:
        chosen = []
        slugs = sorted({r.get('slug') for r in records if r.get('status') == 'FOUND'})
        for slug in slugs:
            chosen.append([r for r in records if r.get('slug') == slug and r.get('status') == 'FOUND'][-1])
    output = ROOT / 'results' / 'compatibility'
    output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        for record in chosen:
            result, folder = test_one(playwright, record, output, args.pause_ms)
            print(f"{record['slug'].upper()}: {result['status']} | stages={len(result['stages_verified'])}/4"
                  f" | workers={len(result['service_worker_urls_observed'])}"
                  f" | requests_observed={result['network_request_count']}")
            print(' ', result['reason'])
            print('  Evidence:', folder)
    print('Note: WORKFLOW_OK_ACTIVATION_UNVERIFIED is not a privacy/security PASS.')


if __name__ == '__main__':
    main()
