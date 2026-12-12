#!/usr/bin/env python3
"""Run repeated Milestone 10 activation probes using version-pinned extension snapshots.

No extension source is modified. No network payload is captured. Each trial is a
fresh, isolated Chromium profile via runtime_activation.run().
"""
import argparse
import csv
import hashlib
import json
import shutil
import sys
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STAGES = ('home', 'product', 'cart', 'checkout')
FIELDS = (
    'batch_id', 'extension', 'trial', 'run_id', 'status', 'registration_observed',
    'localhost_js', 'witness_count', 'stages_verified', 'browser_version',
    'extension_version', 'snapshot_sha256', 'run_path', 'reason',
)


def utc():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def hash_tree(directory):
    """Digest paths and file bytes in a sorted, portable order."""
    digest = hashlib.sha256()
    files = sorted((p for p in directory.rglob('*') if p.is_file()),
                   key=lambda p: p.relative_to(directory).as_posix())
    for path in files:
        name = path.relative_to(directory).as_posix().encode('utf-8')
        digest.update(len(name).to_bytes(8, 'big'))
        digest.update(name)
        with path.open('rb') as handle:
            while True:
                block = handle.read(1024 * 1024)
                if not block:
                    break
                digest.update(block)
    return digest.hexdigest(), len(files)


def choose_record(records, slug):
    """Use last valid inventory row, mirroring Milestone 10 selection."""
    options = [r for r in records if r.get('slug') == slug and r.get('status') == 'FOUND']
    if not options:
        raise ValueError(f'{slug}: not FOUND in inventory; rerun inventory.py')
    valid = [r for r in options if (Path(r.get('path') or '') / 'manifest.json').is_file()]
    if not valid:
        raise ValueError(f'{slug}: inventory extension directory unavailable; refresh inventory.py')
    return valid[-1]


def snapshot_extension(record, folder):
    """Make an immutable-for-this-batch source copy with a recorded file digest."""
    original = Path(record['path'])
    destination = folder / 'extension_snapshot'
    if destination.exists():
        raise FileExistsError(destination)
    shutil.copytree(original, destination)
    manifest_path = destination / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
    sha256, count = hash_tree(destination)
    return destination, {
        'extension_name': manifest.get('name'),
        'extension_version': manifest.get('version'),
        'inventory_version': record.get('version'),
        'original_extension_id': record.get('original_id'),
        'snapshot_sha256': sha256,
        'snapshot_file_count': count,
        'manifest_sha256': hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        'manifest_version': manifest.get('manifest_version'),
        'extension_version_mismatch': bool(record.get('version') and manifest.get('version') != record.get('version')),
    }


def trial_row(batch_id, slug, trial, metadata, run_path, snapshot):
    verified = metadata.get('stages_verified') or []
    return {
        'batch_id': batch_id, 'extension': slug, 'trial': trial,
        'run_id': metadata.get('run_id', ''),
        'status': metadata.get('status', 'INCONCLUSIVE'),
        'registration_observed': bool(metadata.get('extension_registration_observed', False)),
        'localhost_js': metadata.get('extension_js_execution_on_localhost', 'UNVERIFIED'),
        'witness_count': int(metadata.get('witness_count') or 0),
        'stages_verified': len(verified),
        'browser_version': metadata.get('browser_version'),
        'extension_version': snapshot.get('extension_version'),
        'snapshot_sha256': snapshot.get('snapshot_sha256'),
        'run_path': str(run_path),
        'reason': metadata.get('reason') or '',
    }


def summarize(rows):
    """Report all trials; never turn a zero-witness run into a confirmed negative."""
    by_extension = {}
    for row in rows:
        by_extension.setdefault(row['extension'], []).append(row)
    summaries = []
    for slug, group in by_extension.items():
        valid = [r for r in group if r['stages_verified'] == 4 and r['registration_observed']]
        witnessed = [r for r in valid if r['localhost_js'] == 'OBSERVED']
        witnesses = [r['witness_count'] for r in valid]
        summaries.append({
            'extension': slug, 'trials': len(group),
            'full_workflows': sum(r['stages_verified'] == 4 for r in group),
            'registration_observed': sum(r['registration_observed'] for r in group),
            'valid_registered_workflows': len(valid),
            'observed_extension_world_trials': len(witnessed),
            'execution_unverified_trials': sum(r['localhost_js'] != 'OBSERVED' for r in group),
            'inconclusive_trials': sum(r['status'] == 'INCONCLUSIVE' for r in group),
            'witness_range_valid_trials': [min(witnesses), max(witnesses)] if witnesses else None,
            'status_counts': dict(Counter(r['status'] for r in group)),
            'interpretation': 'Execution-world observations only; not shopping-feature activation, DOM reads, or exfiltration.',
        })
    return summaries


def write_reports(out, batch, rows):
    summaries = summarize(rows)
    with (out / 'trials.csv').open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows({k: r.get(k) for k in FIELDS} for r in rows)
    write_json(out / 'summary.json', {'batch': batch, 'trials': rows, 'extensions': summaries})
    md = [f'# Runtime activation repeated-trial report', '',
          f"Batch: `{batch['batch_id']}`",
          f"Started (UTC): {batch['started_at']}",
          f"Completed (UTC): {batch['finished_at']}",
          f"Trials per extension: {batch['trials_per_extension']}",
          f"Pause per stage: {batch['pause_ms']} ms; headed: {not batch['headless']}", '',
          '| Extension | Trials | Full workflows | Registered | JS observed | Inconclusive |',
          '|---|---:|---:|---:|---:|---:|']
    for s in summaries:
        md.append(f"| {s['extension']} | {s['trials']} | {s['full_workflows']} | {s['registration_observed']} | {s['observed_extension_world_trials']} | {s['inconclusive_trials']} |")
    md += ['', '## Run-by-run observations', '',
           '| Extension | Trial | Status | Stages | Registration | Witnesses |',
           '|---|---:|---|---:|---|---:|']
    for r in rows:
        md.append(f"| {r['extension']} | {r['trial']} | {r['status']} | {r['stages_verified']}/4 | {r['registration_observed']} | {r['witness_count']} |")
    md += ['', '## Interpretation and limitations', '',
           '- All trials use a snapshot of a single installed extension version per extension; see each snapshot_info.json.',
           '- Each trial uses a fresh isolated Chromium profile and the same four localhost stages.',
           '- Observing an isolated execution world is not proof of content reads, shopping-specific UI activation, or transmission.',
           '- No witness is **UNVERIFIED**, not evidence that the extension never executed.',
           '- No external traffic payloads or canary transmissions were assessed.',
           '- Trials are sequential and share the same host/network; browser services and timing can vary.',
           '- Browser build version and run metadata are preserved in each trial directory.',
           '- Do not compare different extension versions without explicitly identifying the version change.',
           '']
    (out / 'report.md').write_text('\n'.join(md), encoding='utf-8')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Repeated CDP activation experiments with pinned extension versions')
    parser.add_argument('--extension', action='append', required=True, help='Inventory slug; repeat this option for multiple extensions')
    parser.add_argument('--trials', type=int, default=5, help='Trials per extension (default: 5)')
    parser.add_argument('--inventory', type=Path, default=ROOT / 'results' / 'inventory.csv')
    parser.add_argument('--pause-ms', type=int, default=500)
    parser.add_argument('--headless', action='store_true', help='Commercial extension behavior may differ in headless')
    parser.add_argument('--output', type=Path, default=ROOT / 'results' / 'activation_batches')
    args = parser.parse_args(argv)
    if not 1 <= args.trials <= 100:
        parser.error('--trials must be between 1 and 100')
    if not 0 <= args.pause_ms <= 10000:
        parser.error('--pause-ms must be between 0 and 10000')
    slugs = list(dict.fromkeys(args.extension))

    # Imported after argument parsing so report-only unit tests do not need Playwright.
    from compatibility import inventory_records, preflight
    from runtime_activation import run
    from playwright.sync_api import sync_playwright

    preflight()
    records = inventory_records(args.inventory)
    selected = []
    for slug in slugs:
        try:
            selected.append((slug, choose_record(records, slug)))
        except ValueError as exc:
            parser.error(str(exc))

    batch_id = 'batch_' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid.uuid4().hex[:8]
    out = args.output / batch_id
    out.mkdir(parents=True, exist_ok=False)
    batch = {'batch_id': batch_id, 'started_at': utc(), 'finished_at': None,
             'trials_per_extension': args.trials, 'pause_ms': args.pause_ms,
             'headless': args.headless, 'requested_extensions': slugs,
             'inventory_file': str(args.inventory), 'snapshot_info': {}}
    rows = []
    write_json(out / 'batch.json', batch)
    try:
        with sync_playwright() as playwright:
            for slug, record in selected:
                source_dir = out / 'snapshots' / slug
                source_dir.mkdir(parents=True, exist_ok=True)
                try:
                    snapshot, info = snapshot_extension(record, source_dir)
                    batch['snapshot_info'][slug] = info
                    write_json(source_dir / 'snapshot_info.json', info)
                    print(f"{slug.upper()}: pinned version={info['extension_version']} files={info['snapshot_file_count']} sha256={info['snapshot_sha256'][:12]}...", flush=True)
                    if info['extension_version_mismatch']:
                        print(f"  WARNING: manifest version differs from inventory: {info['inventory_version']}", flush=True)
                except Exception as exc:
                    batch['snapshot_info'][slug] = {'snapshot_error': f'{type(exc).__name__}: {exc}'}
                    print(f'{slug.upper()}: snapshot failed: {exc}', flush=True)
                    # No valid trial can be run without a frozen source.
                    for trial in range(1, args.trials + 1):
                        rows.append(trial_row(batch_id, slug, trial, {'status':'INCONCLUSIVE',
                            'reason':'Extension snapshot unavailable', 'stages_verified':[]}, '', {}))
                    write_reports(out, {**batch, 'finished_at': utc()}, rows)
                    continue

                run_root = out / 'runs' / slug
                run_root.mkdir(parents=True, exist_ok=True)
                for trial in range(1, args.trials + 1):
                    print(f'  {slug}: trial {trial}/{args.trials}', flush=True)
                    try:
                        meta, path = run(playwright, snapshot, slug, record['original_id'].lower(),
                                         run_root, pause_ms=args.pause_ms, headed=not args.headless)
                        # Annotate the saved result without changing the original runtime probe behavior.
                        meta.update({'batch_id': batch_id, 'batch_trial': trial,
                                     'extension_version': info['extension_version'],
                                     'extension_snapshot_sha256': info['snapshot_sha256'],
                                     'extension_manifest_sha256': info['manifest_sha256']})
                        write_json(path / 'metadata.json', meta)
                        row = trial_row(batch_id, slug, trial, meta, path, info)
                    except Exception as exc:
                        # Preserve unexpected runner exceptions as inconclusive, not missing trials.
                        row = trial_row(batch_id, slug, trial,
                            {'status':'INCONCLUSIVE','reason':f'{type(exc).__name__}: {exc}',
                             'stages_verified':[]}, '', info)
                    rows.append(row)
                    print(f"    {row['status']} | stages={row['stages_verified']}/4 | registration={row['registration_observed']} | witnesses={row['witness_count']}", flush=True)
                    write_reports(out, {**batch, 'finished_at': utc()}, rows)
    finally:
        batch['finished_at'] = utc()
        write_json(out / 'batch.json', batch)
        write_reports(out, batch, rows)
    print('\nREPORT:', out / 'report.md')
    print('TRIALS:', out / 'trials.csv')
    return 0


if __name__ == '__main__':
    sys.exit(main())
