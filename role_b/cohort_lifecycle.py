#!/usr/bin/env python3
"""Run the existing repeated_lifecycle.py across the four non-RetailMeNot cohort extensions.

This is a cross-extension orchestrator, not a new network capture engine.
Every extension has its own version-pinned batch. No Camelizer runs.
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXTENSIONS = ('honey', 'capital_one', 'rakuten', 'student_beans')
FIELDS = ('extension', 'condition', 'status', 'n', 'median_external_requests',
          'min_external_requests', 'max_external_requests', 'median_external_hosts',
          'pinned_version', 'snapshot_sha256', 'browser_versions', 'source_report')

# Context supplied by Role D; these are hypotheses to evaluate, NOT observed behavior.
DISCLOSURE_QUESTIONS = {
    'honey': 'Does any verified extension-attributed traffic include URLs or contents from non-shopping pages?',
    'capital_one': 'Does any verified extension-attributed traffic include non-shopping URLs, address or test-payment canaries?',
    'rakuten': 'Does behavior change on supported merchants or order-confirmation pages versus localhost?',
    'student_beans': 'Are visited URLs or page data sent to Student Beans servers, or is the brand lookup performed locally?',
}


def read_batch(report_file: Path) -> dict:
    """Read one existing Milestone 14 summary; do not guess missing fields."""
    info = json.loads((report_file.parent / 'summary.json').read_text(encoding='utf-8'))
    batch, summary = info['batch'], info['summary']
    return {'batch': batch, 'summary': summary, 'report_path': str(report_file)}


def summarize_rows(ext: str, outcome: dict) -> list[dict]:
    if outcome.get('status') != 'finished':
        return [dict(extension=ext, condition=c, status='NOT_AVAILABLE', n=0,
                     median_external_requests='', min_external_requests='', max_external_requests='',
                     median_external_hosts='', pinned_version='', snapshot_sha256='',
                     browser_versions='', source_report='')
                for c in ('first_launch_idle', 'initialized_idle', 'initialized_shopping')]
    data = outcome['data']; batch = data['batch']; summary = data['summary']
    rows = []
    for condition in ('first_launch_idle', 'initialized_idle', 'initialized_shopping'):
        stats = summary['by_condition'][condition]
        req = stats['external_requests']; hosts = stats['external_host_counts']
        rows.append(dict(extension=ext, condition=condition,
                         status='DESCRIPTIVE_ONLY' if req['n'] else 'INCONCLUSIVE',
                         n=req['n'], median_external_requests=req['median'],
                         min_external_requests=req['min'], max_external_requests=req['max'],
                         median_external_hosts=hosts['median'],
                         pinned_version=batch.get('extension_version', ''),
                         snapshot_sha256=batch.get('snapshot_sha256', ''),
                         browser_versions=';'.join(summary.get('browser_versions_seen', [])),
                         source_report=data['report_path']))
    return rows


def format_number(value):
    return '—' if value is None or value == '' else str(value)


def write_cohort_report(out: Path, results: dict, selected: list[str], repetitions: int, seconds: float):
    rows = [row for ext in selected for row in summarize_rows(ext, results[ext])]
    with (out / 'cohort_trials_summary.csv').open('w', encoding='utf-8', newline='') as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader(); writer.writerows(rows)
    (out / 'cohort_summary.json').write_text(json.dumps({
        'selected_extensions': selected, 'requested_repetitions_per_extension': repetitions,
        'window_seconds': seconds, 'results': results, 'disclosure_questions': {
            x: DISCLOSURE_QUESTIONS[x] for x in selected}}, indent=2) + '\n', encoding='utf-8')
    md = [
        '# Cross-extension profile lifecycle comparison', '',
        f'**Cohort:** {", ".join(selected)} (RetailMeNot previously tested separately)',
        f'**Protocol:** {repetitions} repetitions × 3 conditions × {seconds:g} seconds per selected extension', '',
        '| Extension | Version | Valid repetitions | First-launch idle median | Previously launched idle median | Previously launched shopping median | Shopping − idle median (paired) |',
        '|---|---|---:|---:|---:|---:|---:|',
    ]
    for ext in selected:
        result = results[ext]
        if result['status'] != 'finished':
            md.append(f'| {ext} | — | 0/{repetitions} | — | — | — | — |')
            continue
        d = result['data']; s = d['summary']; b = d['batch']
        def median(c):
            return format_number(s['by_condition'][c]['external_requests']['median'])
        delta = s['paired_differences']['shopping_minus_initialized_idle']['median']
        md.append(f"| {ext} | {b.get('extension_version', 'unknown')} | {s['valid_repetitions']}/{s['requested_repetitions']} | {median('first_launch_idle')} | {median('initialized_idle')} | {median('initialized_shopping')} | {format_number(delta)} |")
    md += ['', '## Research questions informed by Role D (not findings)', '']
    for ext in selected:
        md.append(f'- **{ext}:** {DISCLOSURE_QUESTIONS[ext]}')
    md += ['', '## Conditions and interpretation', '',
           '- Each extension is pinned to its own version and source hash for its batch. These snapshots may differ from the versions Role A or D reviewed.',
           '- Previously launched = brief warmup then restart, not logged in or proven onboarding complete.',
           '- Browser-context request counts may include automatically opened pages and do not establish which process initiated a request.',
           '- Startup requests before Playwright listeners attached may be missed; extension background requests may be missed.',
           '- Localhost shopping is not equivalent to activation on a supported retail domain.',
           '- Higher counts during shopping do not establish causation or transmission of sensitive values.',
           '- No request bodies, headers, URL paths/queries, or customer canaries are analyzed; exfiltration is NOT_ASSESSED.',
           '- Descriptive comparison only; all failed/inconclusive runs remain in the underlying per-extension batches.',
           '', '## Source reports', '']
    for ext in selected:
        result = results[ext]
        if result['status'] == 'finished':
            md.append(f"- **{ext}**: `{result['data']['report_path']}`")
        else:
            md.append(f"- **{ext}**: FAILED — {result.get('reason', 'unknown error')}")
    (out / 'cohort_report.md').write_text('\n'.join(md) + '\n', encoding='utf-8')
    return rows


def main(argv=None):
    p = argparse.ArgumentParser(description='Cross-extension lifecycle comparison, excluding RetailMeNot (already measured)')
    p.add_argument('--repetitions', type=int, default=3)
    p.add_argument('--window-seconds', type=float, default=20)
    p.add_argument('--pause-ms', type=int, default=400)
    p.add_argument('--seed', type=int, default=20261202)
    p.add_argument('--only', nargs='+', choices=EXTENSIONS, default=list(EXTENSIONS))
    p.add_argument('--inventory-default', type=Path, default=ROOT / 'results' / 'inventory_default.csv')
    p.add_argument('--inventory-student', type=Path, default=ROOT / 'results' / 'inventory.csv')
    p.add_argument('--headless', action='store_true')
    args = p.parse_args(argv)
    if not 1 <= args.repetitions <= 20: p.error('--repetitions must be 1–20')
    if not 8 <= args.window_seconds <= 120: p.error('--window-seconds must be 8–120')
    if not (ROOT / 'repeated_lifecycle.py').is_file(): p.error('repeated_lifecycle.py not found beside this script')
    if not (ROOT / 'profile_lifecycle.py').is_file(): p.error('profile_lifecycle.py not found beside this script')
    selected = list(dict.fromkeys(args.only))
    for ext in selected:
        inv = args.inventory_student if ext == 'student_beans' else args.inventory_default
        if not inv.is_file(): p.error(f'Inventory missing for {ext}: {inv}')
    batch_dir = ROOT / 'results' / 'cohort_lifecycle' / ('cohort_' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid.uuid4().hex[:8])
    batch_dir.mkdir(parents=True)
    print('COHORT:', ', '.join(selected), flush=True)
    print('OUTPUT:', batch_dir, flush=True)
    results = {}
    for idx, ext in enumerate(selected, 1):
        inv = args.inventory_student if ext == 'student_beans' else args.inventory_default
        log_file = batch_dir / f'{ext}.log'
        cmd = [sys.executable, str(ROOT / 'repeated_lifecycle.py'), '--extension', ext,
               '--inventory', str(inv), '--repetitions', str(args.repetitions),
               '--window-seconds', str(args.window_seconds), '--pause-ms', str(args.pause_ms),
               '--seed', str(args.seed + idx)]
        if args.headless: cmd.append('--headless')
        print(f'\n[{idx}/{len(selected)}] {ext}: starting', flush=True)
        found_report = None
        with log_file.open('w', encoding='utf-8') as log:
            try:
                process = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', bufsize=1)
                assert process.stdout is not None
                for line in process.stdout:
                    print(line, end='', flush=True)
                    log.write(line); log.flush()
                    if line.startswith('REPORT: '):
                        found_report = Path(line.partition(': ')[2].strip())
                returncode = process.wait()
                if not found_report or not found_report.is_file():
                    raise RuntimeError(f'No validated report path; child exit code {returncode}')
                results[ext] = {'status': 'finished', 'exit_code': returncode,
                                'data': read_batch(found_report)}
                if returncode != 0:
                    results[ext]['warning'] = f'{returncode}: some repetitions inconclusive'
            except Exception as err:
                results[ext] = {'status': 'failed', 'reason': f'{type(err).__name__}: {err}',
                                'log_path': str(log_file)}
                print('FAILED:', results[ext]['reason'], flush=True)
        # Save intermediate summary, including failures. Continue with other extensions.
        write_cohort_report(batch_dir, results | {
            x: {'status': 'failed', 'reason': 'Not yet attempted'}
            for x in selected if x not in results}, selected, args.repetitions, args.window_seconds)
    print('\nCOHORT REPORT:', batch_dir / 'cohort_report.md')
    print('COHORT CSV:', batch_dir / 'cohort_trials_summary.csv')
    return 0 if all(v['status'] == 'finished' and v.get('exit_code') == 0 for v in results.values()) else 2


if __name__ == '__main__':
    raise SystemExit(main())
