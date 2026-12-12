#!/usr/bin/env python3
"""Role B: compare extension execution-world creation on two local page types.

Evidence is about execution contexts, not DOM reads, shopping-feature activation,
or data exfiltration. Commercial extension source code is never modified.
"""
import argparse
import csv
import hashlib
import json
import shutil
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
EXTENSION_IDS = {
    'honey': 'bmnlcjabgnpnenekpadlanbbkooimhnj',
    'capital_one': 'nenlahapcbofgnanklpelkaejcehkggg',
    'rakuten': 'chhjbpecpncaggjpdakmflnfcopglcmi',
    'retailmenot': 'jjfblogammkiefalfpafidabbnamoknm',
    'student_beans': 'pdmhehfogekmpmdoemhabjpaiadagpgp',
    'camelizer': 'ghnomdcacenbmilgjigehppbamfndblo',
}


def utc():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def extension_id_from_origin(origin):
    url = urlsplit(origin or '')
    host = (url.hostname or '').lower()
    if url.scheme == 'chrome-extension' and len(host) == 32 and all('a' <= c <= 'p' for c in host):
        return host
    return None


def select_extension(path, slug):
    with path.open(newline='', encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    rows = [r for r in rows if r.get('slug') == slug and r.get('status') == 'FOUND'
            and r.get('original_id', '').lower() == EXTENSION_IDS.get(slug)]
    # Inventory may contain several versions. Select highest version by numeric components.
    def version_key(row):
        return tuple(int(v) for v in (row.get('version') or '0').split('.') if v.isdigit())
    rows.sort(key=version_key, reverse=True)
    for row in rows:
        source = Path(row['path'])
        if (source / 'manifest.json').is_file():
            return source, row
    raise ValueError(f'{slug}: no accessible FOUND version in {path}. Refresh profile inventory.')


def snapshot_hash(directory):
    sha = hashlib.sha256()
    count = 0
    for path in sorted(p for p in directory.rglob('*') if p.is_file()):
        rel = path.relative_to(directory).as_posix().encode('utf-8')
        sha.update(len(rel).to_bytes(4, 'big'))
        sha.update(rel)
        with path.open('rb') as f:
            while chunk := f.read(1024 * 1024):
                sha.update(chunk)
        count += 1
    return sha.hexdigest(), count


class NeutralHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if urlsplit(self.path).path != '/neutral':
            self.send_error(404)
            return
        body = (b'<!doctype html><html><head><title>Neutral local page</title></head>'
                b'<body><h1>Neutral local test page</h1>'
                b'<p>No storefront, account, checkout, or canary fields.</p></body></html>')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def witness_for_frame(contexts, expected_id, frame_id):
    if not frame_id:
        return []
    return [{'timestamp': ctx['timestamp'], 'frame_id': frame_id,
             'world_name': ctx['world_name'], 'is_default': ctx['is_default']}
            for ctx in contexts if ctx['extension_id'] == expected_id and ctx['frame_id'] == frame_id]


def observe(playwright, source, extension_id, url, page_type, folder, pause_ms):
    """Fresh browser profile per page type, CDP listener on the test tab only."""
    profile = Path(tempfile.mkdtemp(prefix='scope_probe_'))
    context = None
    session = None
    meta = {'page_type': page_type, 'url_origin': f'{urlsplit(url).scheme}://{urlsplit(url).netloc}',
            'started_at': utc(), 'status': 'INCONCLUSIVE', 'reason': None,
            'registered': False, 'witnesses': 0, 'observed': False, 'response_status': None,
            'browser_version': None}
    contexts = []
    frames = []
    try:
        staged = profile / 'extension'
        shutil.copytree(source, staged)
        args = [f'--disable-extensions-except={staged}', f'--load-extension={staged}']
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=str(profile / 'browser'), channel='chromium', headless=False,
            viewport={'width': 1100, 'height': 750}, args=args, timeout=25000)
        meta['browser_version'] = context.browser.version if context.browser else None
        page = context.new_page()
        session = context.new_cdp_session(page)

        def on_ctx(message):
            item = message.get('context') or {}
            aux = item.get('auxData') or {}
            contexts.append({'timestamp': utc(), 'frame_id': aux.get('frameId'),
                             'extension_id': extension_id_from_origin(item.get('origin', '')),
                             'world_name': str(item.get('name') or '')[:160],
                             'is_default': aux.get('isDefault')})

        def on_frame(message):
            frame = message.get('frame') or {}
            frames.append({'id': frame.get('id'), 'url': frame.get('url', ''), 'time': utc()})

        session.on('Runtime.executionContextCreated', on_ctx)
        session.on('Page.frameNavigated', on_frame)
        session.send('Page.enable')
        session.send('Runtime.enable')
        response = page.goto(url, wait_until='domcontentloaded', timeout=20000)
        meta['response_status'] = response.status if response else None
        if meta['response_status'] != 200:
            raise RuntimeError(f'Unexpected HTTP response {meta["response_status"]}')
        page.locator('body').wait_for(timeout=5000)
        if pause_ms:
            page.wait_for_timeout(pause_ms)
        # Find the target main-frame ID through its navigated URL (not merely its hostname).
        matching = [f for f in frames if f['url'] == page.url]
        frame_id = matching[-1]['id'] if matching else None
        witnesses = witness_for_frame(contexts, extension_id, frame_id)
        write_json(folder / 'witnesses.json', witnesses)
        worker_ids = {extension_id_from_origin(w.url) for w in context.service_workers}
        meta['registered'] = extension_id in worker_ids
        meta['witnesses'] = len(witnesses)
        meta['observed'] = bool(witnesses)
        meta['status'] = 'EXECUTION_CONTEXT_OBSERVED' if witnesses else 'EXECUTION_UNVERIFIED'
        if not meta['registered']:
            meta['status'] = 'INCONCLUSIVE'
            meta['reason'] = 'Expected service worker registration was not observed'
        page.screenshot(path=str(folder / 'page.png'))
    except Exception as exc:
        meta['status'] = 'INCONCLUSIVE'
        meta['reason'] = f'{type(exc).__name__}: {exc}'
    finally:
        if session:
            try: session.detach()
            except Exception: pass
        if context:
            try: context.close()
            except Exception: pass
        for i in range(12):
            try:
                shutil.rmtree(profile)
                break
            except OSError as exc:
                if i == 11: meta['cleanup_warning'] = str(exc)[:250]
                time.sleep(.3)
        meta['finished_at'] = utc()
        write_json(folder / 'metadata.json', meta)
        if not (folder / 'witnesses.json').exists():
            write_json(folder / 'witnesses.json', [])
    return meta


def main():
    parser = argparse.ArgumentParser(description='Compare extension-associated isolated worlds on shopping vs neutral localhost pages')
    parser.add_argument('--extension', required=True, choices=sorted(EXTENSION_IDS))
    parser.add_argument('--inventory', type=Path, default=ROOT / 'results/inventory.csv')
    parser.add_argument('--pause-ms', type=int, default=1200)
    parser.add_argument('--store-url', default='http://127.0.0.1:8765/')
    args = parser.parse_args()
    if args.pause_ms < 0 or args.pause_ms > 30000:
        parser.error('--pause-ms must be between 0 and 30000')
    source, record = select_extension(args.inventory, args.extension)
    run_id = f'scope_{args.extension}_{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}_{uuid.uuid4().hex[:8]}'
    out = ROOT / 'results' / 'targeted_scope' / run_id
    out.mkdir(parents=True)
    digest, files = snapshot_hash(source)
    # Pin a single source tree for both page conditions. Never modify the source tree.
    pinned = out / 'source_snapshot'
    shutil.copytree(source, pinned)
    digest_pinned, _ = snapshot_hash(pinned)
    if digest != digest_pinned:
        raise RuntimeError('Source directory changed during snapshot; rerun with a stable extension directory')
    neutral = ThreadingHTTPServer(('127.0.0.1', 0), NeutralHandler)
    thread = threading.Thread(target=neutral.serve_forever, daemon=True)
    thread.start()
    try:
        scenarios = [('shopping_home', f'{args.store_url}?run_id={run_id}'),
                     ('neutral_page', f'http://127.0.0.1:{neutral.server_port}/neutral')]
        with sync_playwright() as p:
            results = {}
            for name, url in scenarios:
                folder = out / name
                folder.mkdir()
                meta = observe(p, pinned, EXTENSION_IDS[args.extension], url, name, folder, args.pause_ms)
                results[name] = meta
                print(f'{name.upper()}: {meta["status"]} | registration={meta["registered"]}'
                      f' | witnesses={meta["witnesses"]} | HTTP={meta["response_status"]}')
                if meta['reason']:
                    print('  Note:', meta['reason'])
    finally:
        neutral.shutdown()
        neutral.server_close()
        thread.join(timeout=2)
    summary = {'run_id': run_id, 'extension': args.extension, 'version': record.get('version'),
               'source_sha256': digest, 'source_files': files, 'inventory': str(args.inventory),
               'results': results, 'limitations': [
                   'Both pages run on loopback HTTP origins; this is not a test of arbitrary remote domains.',
                   'Separate fresh profiles are used; timing and first-run onboarding may vary.',
                   'Only the tab CDP execution contexts are measured, not DOM property reads.',
                   'Execution-world creation is not proof of data access, feature activation, or transmission.',
                   'A missing witness is execution unverified, not confirmed absence.',
                   'The shopping scenario tests the homepage only; the existing four-stage runner tests checkout.'
               ]}
    write_json(out / 'summary.json', summary)
    print('REPORT:', out / 'summary.json')
    return int(any(m['status'] == 'INCONCLUSIVE' for m in results.values()))


if __name__ == '__main__':
    raise SystemExit(main())
