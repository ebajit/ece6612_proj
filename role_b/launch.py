#!/usr/bin/env python3
"""Isolated Playwright Chromium smoke test for an installed extension.

NOTE: Unpacked extension IDs may differ from Chrome Web Store IDs; Chromium
launch success is not evidence of successful extension activation.
"""
import argparse
import csv
import json
import shutil
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--inventory', type=Path, default=Path('results/inventory.csv'))
    parser.add_argument('--extension', default='keepa')
    parser.add_argument('--url', default='https://example.com/')
    parser.add_argument('--headed', action='store_true', help='Display the browser for manual verification')
    args = parser.parse_args()

    with args.inventory.open(newline='', encoding='utf-8') as f:
        records = [r for r in csv.DictReader(f) if r['slug'] == args.extension and r['status'] == 'FOUND']
    if not records:
        raise SystemExit('Extension missing from inventory. Run inventory.py first.')
    if len(records) > 1:
        print('Multiple versions found; selecting the last entry. Review inventory.csv if needed.')
    record = records[-1]
    src = Path(record['path'])
    dest = Path('work/extensions').resolve() / args.extension
    profile = Path('work/profiles').resolve() / args.extension
    outputs = Path('results/launch').resolve() / args.extension
    outputs.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        shutil.copytree(src, dest)
    if not (dest / 'manifest.json').exists():
        raise SystemExit('Staged extension is missing manifest.json')
    profile.mkdir(parents=True, exist_ok=True)

    print('Staged extension:', dest)
    print('Isolated profile:', profile)
    print('Original Chrome profile is not used as the test profile.')
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile),
            channel='chromium',
            headless=not args.headed,
            args=[f'--disable-extensions-except={dest}', f'--load-extension={dest}'],
        )
        try:
            page = context.new_page()
            page.goto(args.url, wait_until='domcontentloaded', timeout=30000)
            page.wait_for_timeout(2500)
            workers = [w.url for w in context.service_workers]
            print('Opened:', page.url)
            print('Extension service workers:', json.dumps(workers, indent=2))
            print('WARNING: Some extensions have no active service worker. No worker is not conclusive.')
            page.screenshot(path=str(outputs / 'page.png'), full_page=True)
            report = {
                'source_extension_id': record['original_id'],
                'manifest_version': record['manifest_version'],
                'extension_version': record['version'],
                'staged_extension': str(dest),
                'test_profile': str(profile),
                'navigated_url': page.url,
                'service_workers': workers,
                'status': 'BROWSER_LAUNCHED_NOT_EXTENSION_VERIFIED',
            }
            (outputs / 'launch.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
            if args.headed:
                print('Inspect chrome://extensions in this test browser if needed.')
                input('Press Enter to close this test browser...')
            print('Wrote:', outputs / 'launch.json')
        finally:
            context.close()


if __name__ == '__main__':
    main()
