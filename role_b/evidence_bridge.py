#!/usr/bin/env python3
"""Milestone 11: same-run, offline browser-evidence handoff to network analyst.

Does not collect traffic or label network findings. Can analyze an existing M10 run
or initiate a new M10 run. The extension remains unchanged.
"""
import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STAGES = ('home', 'product', 'cart', 'checkout')


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def derive_handoff(folder):
    """Validate source evidence and assemble correlation-only artifacts."""
    folder = Path(folder).resolve()
    meta = read_json(folder / 'metadata.json')
    events = read_json(folder / 'events.json')
    witnesses = read_json(folder / 'witnesses.json')
    run_id = meta.get('run_id')
    if not isinstance(run_id, str) or not run_id.startswith('m10_') or folder.name != run_id:
        raise ValueError('Expected an intact Milestone 10 run directory with matching run_id')
    if not isinstance(events, list) or not isinstance(witnesses, list):
        raise ValueError('Unexpected events/witnesses format')
    event_stages = [e for e in events if e.get('event') in ('stage_started', 'stage_verified')
                    and e.get('stage') in STAGES and e.get('timestamp')]
    verified = [e.get('stage') for e in event_stages if e['event'] == 'stage_verified']
    stage_ok = meta.get('stages_verified', []) == list(STAGES) and verified == list(STAGES)
    runtime_observed = bool(witnesses) and meta.get('extension_js_execution_on_localhost') == 'OBSERVED'
    context_status = meta.get('status', 'INCONCLUSIVE')
    ready = bool(stage_ok and meta.get('status') in
                 ('LOCALHOST_EXTENSION_JS_OBSERVED', 'WORKFLOW_OK_EXECUTION_UNVERIFIED', 'BASELINE_WORKFLOW_OK'))
    canaries = {
        'run_id': run_id,
        'synthetic_only': True,
        'values': {
            'email': {'value': f'shopper+{run_id}@example.invalid', 'first_expected_stage': 'home',
                      'run_unique': True, 'verification': 'email_checked_by_m10_at_each_stage'},
            'shipping_address': {'value': f'42 {run_id} Test Street, Example City, ZZ 00000',
                                 'first_expected_stage': 'checkout', 'run_unique': True,
                                 'verification': 'entered_by_m10_at_checkout_not_readback_verified'},
            'payment_test_number': {'value': '4242 4242 4242 4242', 'first_expected_stage': 'checkout',
                                    'run_unique': False, 'verification': 'entered_by_m10_at_checkout',
                                    'warning': 'Shared standard test value; never treat a standalone match as specific to this run.'},
            'cookie': {'value': f'cookie_{run_id}', 'run_unique': True,
                       'verification': 'expected_from_test_server_but_not_checked_by_m10',
                       'warning': 'Cookie presence must be separately verified before making claims.'},
        },
        'privacy': 'All values are synthetic. Do not use real customer data.'
    }
    timeline = [{'timestamp_utc': e['timestamp'], 'event': e['event'], 'stage': e['stage'],
                 'run_id': run_id} for e in event_stages]
    witness_timeline = [{'timestamp_utc': w.get('timestamp'), 'frame_id': w.get('frame_id'),
                         'world_name': w.get('world_name'), 'is_default': w.get('is_default')}
                        for w in witnesses]
    handoff = {
        'schema_version': '1.0', 'generated_at_utc': datetime.now(timezone.utc).isoformat(),
        'run_id': run_id, 'extension_slug': meta.get('extension_slug'),
        'extension_expected_id': meta.get('extension_expected_id'),
        'browser_version': meta.get('browser_version'),
        'started_at_utc': meta.get('started_at'), 'finished_at_utc': meta.get('finished_at'),
        'source_run_directory': str(folder),
        'source_files': ['metadata.json', 'events.json', 'witnesses.json'],
        'browser_workflow': {'status': context_status, 'all_stages_verified': stage_ok,
                             'verified_stages': meta.get('stages_verified', [])},
        'extension_registration_observed': bool(meta.get('extension_registration_observed')),
        'localhost_extension_world_observed': runtime_observed,
        'witness_count': len(witnesses),
        'stage_timeline': timeline, 'runtime_witnesses': witness_timeline,
        'payload_analysis': 'NOT_ASSESSED', 'dom_read': 'NOT_ASSESSED',
        'shopping_feature_activation': 'UNVERIFIED',
        'capture_correlation': 'NOT_PERFORMED',
        'handoff_status': 'READY_FOR_INDEPENDENT_CAPTURE_CORRELATION' if ready else 'INCONCLUSIVE',
        'limitations': [
            'No packet, HAR, or request-body capture is performed here.',
            'Run ID in evidence does not imply that an independently captured trace used the same browser session.',
            'Correlate only network evidence explicitly collected during this exact run; other run IDs are not interchangeable.',
            'Witnesses establish an extension-associated isolated execution context, not DOM reads or transmitted canaries.',
            'Even a matching canary in traffic requires investigation of request origin and destination.',
            'Run-specific email/address are stronger correlation markers than the shared payment test number.',
            'Milestone 10 did not verify the presence of the synthetic cookie.'
        ]
    }
    return handoff, canaries, timeline


def write_handoff(folder):
    folder = Path(folder).resolve()
    handoff, canaries, timeline = derive_handoff(folder)
    save_json(folder / 'role_c_handoff.json', handoff)
    save_json(folder / 'canaries.json', canaries)
    with (folder / 'stage_timeline.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=['timestamp_utc', 'event', 'stage', 'run_id'])
        writer.writeheader()
        writer.writerows(timeline)
    doc = [
        '# Same-run evidence handoff', '', f"Run: `{handoff['run_id']}`", '',
        f"Browser workflow: **{handoff['browser_workflow']['status']}**",
        f"Extension-associated localhost world: **{'OBSERVED' if handoff['localhost_extension_world_observed'] else 'UNVERIFIED'}**",
        f"Handoff readiness: **{handoff['handoff_status']}**", '',
        '## Files to share with Role C', '',
        '`role_c_handoff.json`, `canaries.json`, `stage_timeline.csv`, `metadata.json`, `events.json`, and `witnesses.json`.', '',
        'Role C should record the capture start/end UTC timestamps, capture method, run ID, and whether the capture was actually concurrent with this browser run. ',
        'If capture was not concurrent, the records are a *schema example*, not evidence that this run emitted any traffic.', '',
        '## Interpretation', '',
        '- Sensitive-data transmission: **NOT_ASSESSED**.',
        '- DOM reads: **NOT_ASSESSED**.',
        '- Shopping feature activation: **UNVERIFIED**.',
        '- The standard payment-test number is not run-unique.',
        '- Cookie value is expected, but its presence was not verified by Milestone 10.',
        '- No external request payloads are collected by this tool.', '',
        '## Correlation procedure for Role C', '',
        '1. Capture traffic in an authorized, isolated experiment using synthetic values only.',
        '2. Confirm that the capture overlaps **this exact run ID** and its UTC stage times.',
        '3. Inspect permitted request destinations, headers, and bodies for exact/encoded canaries.',
        '4. Validate the request initiator, destination, and how the value became available.',
        '5. Mark unmatched or uncaptured traffic as **NOT_ASSESSED**, not as proof of safety.', ''
    ]
    (folder / 'handoff.md').write_text('\n'.join(doc), encoding='utf-8')
    return handoff, folder


def main():
    parser = argparse.ArgumentParser(description='Build Role C handoff from a same-run Milestone 10 execution')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--existing-run', type=Path, help='Existing results/runtime_activation/m10_* directory')
    group.add_argument('--extension', help='Run a fresh Milestone 10 experiment for this inventory slug')
    parser.add_argument('--inventory', type=Path, default=ROOT / 'results' / 'inventory.csv')
    parser.add_argument('--pause-ms', type=int, default=500)
    parser.add_argument('--headless', action='store_true')
    args = parser.parse_args()
    try:
        if args.existing_run:
            folder = args.existing_run
        else:
            from compatibility import inventory_records, preflight
            from runtime_activation import run
            from playwright.sync_api import sync_playwright
            preflight()
            records = [r for r in inventory_records(args.inventory)
                       if r.get('slug') == args.extension and r.get('status') == 'FOUND']
            if not records:
                raise ValueError('Extension not FOUND in inventory')
            record = records[-1]
            source = Path(record['path']).resolve()
            if not (source / 'manifest.json').is_file():
                raise ValueError('Extension manifest unavailable')
            if not 0 <= args.pause_ms <= 10000:
                raise ValueError('--pause-ms must be 0..10000')
            with sync_playwright() as p:
                _, folder = run(p, source, args.extension, (record.get('original_id') or '').lower() or None,
                                ROOT / 'results' / 'runtime_activation', args.pause_ms, not args.headless)
        result, output = write_handoff(folder)
        print(f"HANDOFF: {result['handoff_status']} | workflow={result['browser_workflow']['status']}"
              f" | witnesses={result['witness_count']} | capture=NOT_PERFORMED")
        print('  Evidence:', output)
        print('  Share role_c_handoff.json, stage_timeline.csv, canaries.json with Role C.')
    except Exception as exc:
        parser.exit(2, f'{type(exc).__name__}: {exc}\n')


if __name__ == '__main__':
    main()
