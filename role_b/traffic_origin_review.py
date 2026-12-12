#!/usr/bin/env python3
"""Offline review of saved repeated_lifecycle experiment events (no new captures).

No payloads/URL paths. Frame hints are not initiator attribution.
Only the five selected research extensions are accepted.
"""
from __future__ import annotations
import argparse
import csv
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

COHORT = ('honey', 'capital_one', 'rakuten', 'retailmenot', 'student_beans')
CONDITIONS = ('first_launch_idle', 'initialized_idle', 'initialized_shopping')
HINTS = ('external_page', 'extension_frame', 'local_storefront', 'frame_unavailable_or_worker', 'browser_or_blank')
BASE = Path(__file__).resolve().parent


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def select_latest(root, extension):
    candidates = []
    for p in sorted((root / 'results' / 'repeated_lifecycle').glob('repeated_lifecycle_*/summary.json')):
        try:
            record = read_json(p)
            if record.get('batch', {}).get('extension') != extension:
                continue
            if record.get('summary', {}).get('valid_repetitions', 0) == 0:
                continue
            candidates.append(p.parent)
        except (ValueError, OSError, KeyError, TypeError):
            pass
    return max(candidates, key=lambda p: p.name) if candidates else None


def analyze_run(meta, events):
    requests = [e for e in events if e.get('event') == 'request']
    external = [e for e in requests if e.get('scheme') in ('http', 'https') and e.get('host')
                and e['host'] not in ('127.0.0.1', 'localhost')]
    by_hint = Counter(e.get('frame_hint', 'unclassified') for e in external)
    by_host_hint = defaultdict(Counter)
    for e in external:
        by_host_hint[e['host']][e.get('frame_hint', 'unclassified')] += 1
    page_events = [e for e in events if e.get('event') in ('page_created', 'page_frame_navigated')]
    page_origins = sorted({e.get('origin', 'unknown') for e in page_events})
    hosts = [{'host': host, 'total': sum(hints.values()),
              **{k: hints[k] for k in HINTS},
              'unclassified': hints['unclassified']}
             for host, hints in by_host_hint.items()]
    hosts.sort(key=lambda h: (-h['total'], h['host']))
    return {
        'run_id': meta.get('run_id'), 'condition': meta.get('condition'), 'status': meta.get('status'),
        'run_path': meta.get('run_path', ''), 'external_requests': len(external),
        'external_hosts': len(hosts), 'all_requests': len(requests),
        'by_frame_hint': dict(sorted(by_hint.items())),
        'page_origins_observed_in_events': page_origins,
        'page_origins_at_end': meta.get('page_origins', []),
        'top_hosts': hosts,
        'event_request_count_matches_meta': len(requests) == meta.get('request_count'),
        'event_external_count_matches_meta': len(external) == meta.get('external_request_count'),
    }


def extract_batch(batch_dir):
    s = read_json(batch_dir / 'summary.json')
    extension = s['batch']['extension']
    if extension not in COHORT:
        raise ValueError('Not one of the five selected study extensions')
    output = {'extension': extension, 'batch': str(batch_dir), 'version': s['batch']['extension_version'],
              'sha256': s['batch']['snapshot_sha256'], 'runs': [], 'valid_repetitions': [],
              'missing': [], 'summary': {}}
    valid_reps = {int(x) for x in s['summary'].get('valid_repetitions', [])} if isinstance(s['summary'].get('valid_repetitions'), list) else None
    # Repetition list in summary contains individual statuses and exact run IDs.
    for rep in s.get('repetitions', []):
        rep_no = int(rep['repetition'])
        valid = rep.get('comparison', {}).get('status') == 'DESCRIPTIVE_ONLY'
        if valid:
            output['valid_repetitions'].append(rep_no)
        for condition in CONDITIONS:
            run_id = rep.get('run_ids', {}).get(condition)
            if not run_id:
                output['missing'].append(f'repetition {rep_no} {condition}: no run ID')
                continue
            run_dir = batch_dir / f'repetition_{rep_no:02d}' / run_id
            try:
                meta = read_json(run_dir / 'metadata.json')
                events = read_json(run_dir / 'events.json')
            except (OSError, ValueError) as exc:
                output['missing'].append(f'{run_dir}: {type(exc).__name__}')
                continue
            if meta.get('run_id') != run_id:
                output['missing'].append(f'{run_dir}: run ID mismatch')
                continue
            analyzed = analyze_run(meta, events)
            analyzed['repetition'] = rep_no
            analyzed['valid_repetition'] = valid
            output['runs'].append(analyzed)
    # Preserve all runs, but summarize only conditions from valid repetitions.
    for condition in CONDITIONS:
        runs = [r for r in output['runs'] if r['valid_repetition'] and r['condition'] == condition]
        counts = [r['external_requests'] for r in runs]
        aggregate = Counter()
        host_counts = Counter()
        origin_counts = Counter()
        for r in runs:
            aggregate.update(r['by_frame_hint'])
            origin_counts.update(set(r['page_origins_observed_in_events'] + r['page_origins_at_end']))
            host_counts.update({h['host']: h['total'] for h in r['top_hosts']})
        output['summary'][condition] = {
            'n': len(runs), 'external_median': statistics.median(counts) if counts else None,
            'external_range': [min(counts), max(counts)] if counts else None,
            'frame_hint_counts_total': dict(sorted(aggregate.items())),
            'frame_hint_fraction_of_external': {k: round(v / sum(aggregate.values()), 4) for k,v in sorted(aggregate.items())} if aggregate else {},
            'observed_page_origin_presence': dict(sorted(origin_counts.items())),
            'top_external_hosts': host_counts.most_common(15),
        }
    return output


def write_outputs(out, analyses):
    out.mkdir(parents=True, exist_ok=True)
    (out / 'traffic_origin_review.json').write_text(json.dumps({'studies': analyses, 'limitations': LIMITATIONS}, indent=2) + '\n', encoding='utf-8')
    columns = ['extension', 'version', 'repetition', 'condition', 'valid_repetition',
               'external_requests', 'external_hosts', 'external_page', 'extension_frame',
               'local_storefront', 'frame_unavailable_or_worker', 'browser_or_blank', 'unclassified',
               'event_request_count_matches_meta', 'event_external_count_matches_meta', 'observed_page_origins']
    with (out / 'per_run_frame_hints.csv').open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=columns); w.writeheader()
        for s in analyses:
            for r in s['runs']:
                hints = r['by_frame_hint']
                w.writerow({'extension': s['extension'], 'version': s['version'],
                            'repetition': r['repetition'], 'condition': r['condition'],
                            'valid_repetition': r['valid_repetition'],
                            'external_requests': r['external_requests'], 'external_hosts': r['external_hosts'],
                            **{k: hints.get(k, 0) for k in HINTS},
                            'unclassified': hints.get('unclassified', 0),
                            'event_request_count_matches_meta': r['event_request_count_matches_meta'],
                            'event_external_count_matches_meta': r['event_external_count_matches_meta'],
                            'observed_page_origins': ';'.join(sorted(set(r['page_origins_observed_in_events'] + r['page_origins_at_end'])))})
    host_columns = ['extension', 'repetition', 'condition', 'host', 'total', *HINTS, 'unclassified']
    with (out / 'per_run_host_hints.csv').open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=host_columns); w.writeheader()
        for s in analyses:
            for r in s['runs']:
                for h in r['top_hosts']:
                    w.writerow({'extension': s['extension'], 'repetition': r['repetition'],
                                'condition': r['condition'], **h})
    lines = ['# Browser-context traffic origin review', '',
             '**Purpose:** evaluate whether large request totals align with external webpage activity using already saved browser-context metadata.', '',
             '**This is NOT definitive request-initiator attribution and contains no customer payloads.**', '',
             '| Extension | Condition | Valid runs | Median external requests | External-page frame hints / all external requests | Unknown/worker hints / all external requests |',
             '|---|---|---:|---:|---:|---:|']
    for s in analyses:
        for cond in CONDITIONS:
            a = s['summary'][cond]
            hint = a['frame_hint_counts_total']; total = sum(hint.values())
            external = hint.get('external_page', 0); unknown = hint.get('frame_unavailable_or_worker', 0)
            lines.append(f"| {s['extension']} | {cond} | {a['n']} | {a['external_median'] if a['external_median'] is not None else 'N/A'} | {external}/{total} | {unknown}/{total} |")
    for s in analyses:
        lines += ['', f"## {s['extension']} (v{s['version']})", '',
                  f"Snapshot SHA256: `{s['sha256']}`  ",
                  f"Evidence batch: `{s['batch']}`", '']
        if s['missing']:
            lines += ['**Incomplete evidence:** ' + '; '.join(s['missing']), '']
        for condition in CONDITIONS:
            a = s['summary'][condition]
            lines += [f'### {condition}', '',
                      'Observed page origins (number of valid runs showing origin): ' +
                      (', '.join(f'`{k}` ({v})' for k, v in a['observed_page_origin_presence'].items()) or 'None recorded'),
                      '', 'Top external hosts (aggregated over valid runs): ' +
                      (', '.join(f'`{h}` ({n})' for h,n in a['top_external_hosts'][:10]) or 'None recorded'), '']
    lines += ['', '## Interpretation limits', '']
    lines += ['- ' + x for x in LIMITATIONS]
    (out / 'traffic_origin_review.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


LIMITATIONS = [
    'A request frame hint is inferred from Playwright Request.frame, not an authenticated initiator identity; service workers and requests without frames often have no reliable frame.',
    'An external-page hint says a request was associated with an external page frame; it does not prove which extension or script caused it.',
    'This analysis only observes requests Playwright surfaced to the browser context after listeners attached; Chrome internal or service-worker traffic may be missed.',
    'The instrumentation records hostnames and coarse page origins, not full visited URLs, paths, payloads, headers or response bodies.',
    'Only valid (DESCRIPTIVE_ONLY) repetitions contribute to summary statistics; individual inconclusive runs remain exported.',
    'Observation windows are short and separate initialized conditions use independently prepared profiles.',
    'Results provide descriptive evidence only; no proof of shopping causation, DOM reads, privacy-policy violation, or exfiltration.',
]


def main(argv=None):
    parser = argparse.ArgumentParser(description='Analyze already saved lifecycle request frame hints and page origins')
    parser.add_argument('--project-root', type=Path, default=BASE)
    parser.add_argument('--batch', action='append', type=Path, default=[],
                        help='Repeat to explicitly include a saved repeated_lifecycle batch folder')
    parser.add_argument('--out', type=Path, default=None)
    args = parser.parse_args(argv)
    root = args.project_root.resolve()
    batches = args.batch or [x for e in COHORT if (x := select_latest(root, e)) is not None]
    if not batches:
        parser.error('No valid repeated_lifecycle batches found. Supply --batch to select one explicitly.')
    analyses = []
    seen = set()
    for batch in batches:
        path = batch.resolve()
        try:
            analysis = extract_batch(path)
        except (OSError, ValueError, KeyError) as exc:
            parser.error(f'{batch}: {type(exc).__name__}: {exc}')
        if analysis['extension'] in seen:
            parser.error(f'Multiple batches for {analysis["extension"]}; choose one per extension.')
        seen.add(analysis['extension'])
        analyses.append(analysis)
    out = args.out or root / 'results' / 'traffic_origin_review'
    write_outputs(out, analyses)
    print('ANALYZED:', ', '.join(a['extension'] for a in analyses))
    print('RUNS:', sum(len(a['runs']) for a in analyses))
    print('REPORT:', out / 'traffic_origin_review.md')
    print('RUN CSV:', out / 'per_run_frame_hints.csv')
    print('HOST CSV:', out / 'per_run_host_hints.csv')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
