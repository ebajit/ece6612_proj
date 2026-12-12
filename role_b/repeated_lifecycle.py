#!/usr/bin/env python3
"""Repeated, version-pinned three-condition Chrome extension lifecycle study.

Additive wrapper around profile_lifecycle.py. Preserves every run, uses one source
snapshot for the whole experiment, rotates condition order across repetitions,
and reports descriptive statistics (not causal effects or canary exfiltration).
"""
import argparse
import csv
import json
import random
import shutil
import tempfile
from contextlib import contextmanager
import statistics
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from profile_lifecycle import STAGES, compare, run_case, utc, write_json

ROOT = Path(__file__).resolve().parent
CONDITIONS = ('first_launch_idle', 'initialized_idle', 'initialized_shopping')
FIELDS = ('repetition', 'order_position', 'condition', 'run_id', 'status',
          'registration_observed', 'warmup_status', 'stages_verified',
          'requests', 'external_requests', 'external_hosts', 'window_seconds',
          'browser_version', 'run_path', 'reason')


def trial_order(repetitions, seed):
    """Balance first positions when possible; randomize order reproducibly."""
    rng = random.Random(seed)
    orders = []
    for rep in range(repetitions):
        first = CONDITIONS[rep % len(CONDITIONS)]
        rest = [c for c in CONDITIONS if c != first]
        rng.shuffle(rest)
        orders.append((first, *rest))
    rng.shuffle(orders)
    return orders


def describe(values):
    values = list(values)
    if not values:
        return {'n': 0, 'median': None, 'min': None, 'max': None,
                'mean': None, 'sample_sd': None}
    return {
        'n': len(values), 'median': statistics.median(values),
        'min': min(values), 'max': max(values),
        'mean': round(statistics.mean(values), 3),
        'sample_sd': round(statistics.stdev(values), 3) if len(values) >= 2 else None,
    }


def aggregate(repetitions):
    """Never silently exclude an incomplete repetition.

    Descriptive summaries use only valid repetitions; report the denominator
    explicitly and preserve every invalid run in the detailed records.
    """
    summaries = {c: {'external_requests': [], 'all_requests': [], 'external_hosts': [],
                     'host_presence': Counter()} for c in CONDITIONS}
    valid = []
    excluded = []
    differences = {'shopping_minus_initialized_idle': [],
                   'first_launch_minus_initialized_idle': []}
    browser_versions = set()
    for rep in repetitions:
        cases = rep['cases']
        for data in cases.values():
            if data.get('browser_version'):
                browser_versions.add(data['browser_version'])
        if rep['comparison']['status'] != 'DESCRIPTIVE_ONLY':
            excluded.append({'repetition': rep['repetition'],
                             'reason': 'One or more prerequisite checks failed',
                             'status_by_condition': {c: cases[c].get('status') for c in CONDITIONS}})
            continue
        valid.append(rep['repetition'])
        for c in CONDITIONS:
            data = cases[c]
            summaries[c]['external_requests'].append(data['external_request_count'])
            summaries[c]['all_requests'].append(data['request_count'])
            summaries[c]['external_hosts'].append(data['external_host_count'])
            summaries[c]['host_presence'].update(set(data.get('external_hosts', {})))
        differences['shopping_minus_initialized_idle'].append(
            cases['initialized_shopping']['external_request_count'] - cases['initialized_idle']['external_request_count'])
        differences['first_launch_minus_initialized_idle'].append(
            cases['first_launch_idle']['external_request_count'] - cases['initialized_idle']['external_request_count'])
    denom = len(valid)
    return {
        'requested_repetitions': len(repetitions),
        'valid_repetitions': denom, 'excluded_repetitions': excluded,
        'browser_versions_seen': sorted(browser_versions),
        'by_condition': {
            c: {
                'external_requests': describe(summaries[c]['external_requests']),
                'all_requests': describe(summaries[c]['all_requests']),
                'external_host_counts': describe(summaries[c]['external_hosts']),
                'host_presence_across_valid_repetitions': dict(sorted(summaries[c]['host_presence'].items())),
            } for c in CONDITIONS
        },
        'paired_differences': {name: describe(nums) for name, nums in differences.items()},
        'interpretation': 'Descriptive differences between separate runs; no causal attribution or payload analysis.',
    }


def write_reports(out, batch, repetitions, summary):
    rows = []
    for rep in repetitions:
        for position, condition in enumerate(rep['order'], start=1):
            meta = rep['cases'][condition]
            rows.append({
                'repetition': rep['repetition'], 'order_position': position,
                'condition': condition, 'run_id': meta.get('run_id'),
                'status': meta.get('status'),
                'registration_observed': meta.get('extension_registration_observed'),
                'warmup_status': meta.get('warmup_status'),
                'stages_verified': len(meta.get('stages_verified') or []),
                'requests': meta.get('request_count'),
                'external_requests': meta.get('external_request_count'),
                'external_hosts': meta.get('external_host_count'),
                'window_seconds': meta.get('observation_seconds'),
                'browser_version': meta.get('browser_version'),
                'run_path': meta.get('run_path'), 'reason': meta.get('reason') or '',
            })
    with (out / 'trials.csv').open('w', newline='', encoding='utf-8') as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    write_json(out / 'summary.json', {'batch': batch, 'summary': summary,
                                      'repetitions': [
                                          {'repetition': rep['repetition'], 'order': rep['order'],
                                           'comparison': rep['comparison'],
                                           'run_ids': {c: rep['cases'][c].get('run_id') for c in CONDITIONS}}
                                          for rep in repetitions]})
    md = ['# Repeated extension profile-lifecycle results', '',
          f"**Extension:** {batch['extension']}  ",
          f"**Pinned version:** {batch['extension_version']}  ",
          f"**Snapshot SHA-256:** `{batch['snapshot_sha256']}`  ",
          f"**Observation window:** {batch['window_seconds']} seconds  ",
          f"**Repetitions:** {summary['valid_repetitions']}/{summary['requested_repetitions']} valid  ",
          f"**Condition-order seed:** {batch['seed']}", '',
          '## Condition summaries (valid repetitions only)', '',
          '| Condition | N | External median | Range | External-host median |',
          '|---|---:|---:|---|---:|']
    for c in CONDITIONS:
        data = summary['by_condition'][c]
        e = data['external_requests']
        h = data['external_host_counts']
        md.append(f"| {c} | {e['n']} | {e['median']} | {e['min']}–{e['max']} | {h['median']} |")
    md += ['', '## Paired external-request differences', '',
           '| Comparison | N | Median | Range |', '|---|---:|---:|---|']
    for label, data in summary['paired_differences'].items():
        md.append(f"| {label} | {data['n']} | {data['median']} | {data['min']}–{data['max']} |")
    md += ['', '## Every observed run', '',
           '| Repetition | Order | Condition | Status | External requests | Hosts | Stages |',
           '|---:|---:|---|---|---:|---:|---:|']
    for r in rows:
        md.append(f"| {r['repetition']} | {r['order_position']} | {r['condition']} | {r['status']} | {r['external_requests']} | {r['external_hosts']} | {r['stages_verified']}/4 |")
    if summary['excluded_repetitions']:
        md += ['', '## Inconclusive repetitions', '']
        for e in summary['excluded_repetitions']:
            md.append(f"- Repetition {e['repetition']}: {e['reason']}; statuses: {e['status_by_condition']}")
    md += ['', '## Interpretation limits', '',
           '- Repetitions use fresh profiles per condition, and separate three-second warmup launches for initialized conditions.',
           '- All conditions within the experiment use the same pinned extension snapshot; condition order is varied but not blinded.',
           '- Observation listeners attach after browser launch and may miss early startup requests.',
           '- Equal durations do not equalize readiness or automatically opened onboarding pages.',
           '- Only browser-context request metadata and external hosts are observed; background traffic may be missed.',
           '- No URLs with paths, request bodies, headers, or canary payloads are captured in these reports.',
           '- These counts do not establish browser-extension request initiators, shopping causation, or data exfiltration.',
           '- The initialized state is a prior launch, not proof of completed onboarding.',
           '- Sample sizes are small; descriptive differences are not hypothesis tests.']
    (out / 'report.md').write_text('\n'.join(md) + '\n', encoding='utf-8')



@contextmanager
def staged_extension(snapshot_path, expected_digest, stage_root=None):
    """Load an unchanged pinned snapshot from a short path outside the evidence tree.

    The evidence snapshot remains in place. The temporary loading copy is
    verified with the same tree-hash function used by batch_activation.py.
    It is removed after all persistent Chromium contexts are closed.
    """
    from batch_activation import hash_tree

    root = Path(stage_root) if stage_root is not None else Path(tempfile.gettempdir())
    if not root.is_dir():
        raise FileNotFoundError(f'Extension staging root does not exist: {root}')
    with tempfile.TemporaryDirectory(prefix='cext_', dir=str(root)) as temp:
        extension_path = Path(temp) / 'extension'
        shutil.copytree(snapshot_path, extension_path)
        # Some Chrome builds cannot read a resource when its absolute path
        # exceeds the traditional Windows MAX_PATH limit. Include resources,
        # not just the extension root, when checking the staged path.
        longest = max((len(str(p.resolve())) for p in extension_path.rglob('*') if p.is_file()),
                      default=len(str(extension_path.resolve())))
        if longest >= 240:
            raise ValueError(f'Staged extension has a long resource path ({longest} chars); '
                             'supply --stage-root C:\\exttest or a similarly short directory')
        copied_digest, copied_count = hash_tree(extension_path)
        if copied_digest != expected_digest:
            raise RuntimeError('Staged extension does not match pinned evidence snapshot '
                               f'(expected {expected_digest}, got {copied_digest})')
        yield extension_path, copied_count


def main(argv=None):
    parser = argparse.ArgumentParser(description='Repeated version-pinned extension profile lifecycle study')
    parser.add_argument('--extension', default='retailmenot')
    parser.add_argument('--repetitions', type=int, default=5)
    parser.add_argument('--window-seconds', type=float, default=20.0)
    parser.add_argument('--pause-ms', type=int, default=400)
    parser.add_argument('--seed', type=int, default=20261201)
    parser.add_argument('--inventory', type=Path, default=ROOT / 'results' / 'inventory.csv')
    parser.add_argument('--headless', action='store_true')
    parser.add_argument('--stage-root', type=Path, default=None,
                        help='Short local directory for temporary extension loading; defaults to OS temp')
    args = parser.parse_args(argv)
    if not 1 <= args.repetitions <= 20:
        parser.error('--repetitions must be between 1 and 20')
    if not 8 <= args.window_seconds <= 120:
        parser.error('--window-seconds must be 8–120')
    if not 0 <= args.pause_ms <= 5000:
        parser.error('--pause-ms must be 0–5000')

    from compatibility import inventory_records, preflight
    from batch_activation import choose_record, snapshot_extension
    from playwright.sync_api import sync_playwright
    preflight()
    record = choose_record(inventory_records(args.inventory), args.extension)
    batch_id = ('repeated_lifecycle_' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
                + '_' + uuid.uuid4().hex[:8])
    out = ROOT / 'results' / 'repeated_lifecycle' / batch_id
    out.mkdir(parents=True, exist_ok=False)
    source_dir = out / 'snapshot'
    source_dir.mkdir()
    source, snap = snapshot_extension(record, source_dir)
    write_json(out / 'snapshot_info.json', snap)
    batch = {'batch_id': batch_id, 'extension': args.extension,
             'extension_version': snap['extension_version'],
             'snapshot_sha256': snap['snapshot_sha256'],
             'window_seconds': args.window_seconds, 'pause_ms': args.pause_ms,
             'repetitions': args.repetitions, 'seed': args.seed, 'headless': args.headless,
             'started_at': utc()}
    print(f"{args.extension.upper()}: pinned version={snap['extension_version']} hash={snap['snapshot_sha256'][:12]}...", flush=True)
    repetitions = []
    with staged_extension(source, snap['snapshot_sha256'], args.stage_root) as (load_source, staged_count):
        batch['loading_copy_sha256'] = snap['snapshot_sha256']
        batch['loading_copy_file_count'] = staged_count
        batch['loading_path_temporary'] = True
        print(f'LOADING: verified short-path copy; files={staged_count}', flush=True)
        with sync_playwright() as p:
            for i, order in enumerate(trial_order(args.repetitions, args.seed), 1):
                print(f'Repetition {i}/{args.repetitions}: {" -> ".join(order)}', flush=True)
                cases = {}
                rep_dir = out / f'repetition_{i:02d}'
                rep_dir.mkdir()
                for condition in order:
                    try:
                        meta, run_path = run_case(p, load_source, record['original_id'], condition,
                                                  rep_dir, args.window_seconds, args.pause_ms,
                                                  not args.headless)
                    except Exception as exc:
                        # Retain an inconclusive record even if a wrapper-level call fails.
                        run_path = rep_dir / f'error_{condition}'
                        run_path.mkdir(exist_ok=True)
                        meta = {'run_id': f'error_{i}_{condition}', 'status': 'INCONCLUSIVE',
                                'reason': f'{type(exc).__name__}: {exc}',
                                'extension_registration_observed': False,
                                'stages_verified': [], 'external_request_count': 0,
                                'external_host_count': 0, 'request_count': 0,
                                'external_hosts': {}, 'observation_seconds': 0}
                        write_json(run_path / 'metadata.json', meta)
                    meta['extension_version'] = snap['extension_version']
                    meta['snapshot_sha256'] = snap['snapshot_sha256']
                    meta['run_path'] = str(run_path)
                    write_json(run_path / 'metadata.json', meta)
                    cases[condition] = meta
                    print(f"  {condition}: {meta['status']} external={meta.get('external_request_count')} hosts={meta.get('external_host_count')} stages={len(meta.get('stages_verified') or [])}/4", flush=True)
                comparison = compare(cases)
                repetitions.append({'repetition': i, 'order': order,
                                    'cases': cases, 'comparison': comparison})
                write_json(rep_dir / 'comparison.json', comparison)
                print('  Comparison:', comparison['status'], flush=True)
    batch['finished_at'] = utc()
    summary = aggregate(repetitions)
    write_json(out / 'batch.json', batch)
    write_reports(out, batch, repetitions, summary)
    print(f"SUMMARY: valid={summary['valid_repetitions']}/{args.repetitions}")
    print('REPORT:', out / 'report.md')
    print('TRIALS:', out / 'trials.csv')
    return 0 if summary['valid_repetitions'] == args.repetitions else 2


if __name__ == '__main__':
    raise SystemExit(main())
