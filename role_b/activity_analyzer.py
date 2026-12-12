"""Analyze existing Milestone 4 compatibility evidence without overclaiming.

No network capture is performed. External request URLs and bodies are NOT available
in these records, so external canary transmission cannot be assessed here.
"""
import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
STAGES = ('home', 'product', 'cart', 'checkout')
LOCAL_HOSTS = {'127.0.0.1', 'localhost', '::1'}


def read_json(path):
    with path.open(encoding='utf-8') as f:
        return json.load(f)


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def is_external(host, scheme):
    return scheme in ('http', 'https') and bool(host) and host.lower() not in LOCAL_HOSTS


def analyze_run(folder):
    metadata = read_json(folder / 'metadata.json')
    events = read_json(folder / 'events.json')
    if not isinstance(events, list) or not isinstance(metadata, dict):
        raise ValueError('metadata.json must be an object and events.json must be an array')

    host_counts = Counter()
    by_phase = defaultdict(Counter)
    phase = 'startup_or_unknown'
    all_requests = 0
    http_requests = 0
    external_requests = 0
    local_requests = 0
    other_requests = 0
    errors = []
    for event in events:
        if not isinstance(event, dict):
            continue
        kind = event.get('event')
        stage = event.get('stage')
        if kind in ('navigation_started', 'action_started') and stage in STAGES:
            phase = stage
        if kind in ('execution_error', 'page_error', 'browser_close_warning'):
            errors.append({'event': kind, 'message': str(event.get('reason') or event.get('message') or '')[:250]})
        if kind != 'request_metadata':
            continue
        all_requests += 1
        scheme = str(event.get('scheme') or '').lower()
        host = event.get('host')
        # The current collector persists the hostname separately. Only local
        # requests retain their full URL. Never infer external payload contents.
        if not host and event.get('url'):
            host = urlsplit(event['url']).hostname
        host = str(host).lower() if host else None
        if scheme in ('http', 'https'):
            http_requests += 1
            if is_external(host, scheme):
                external_requests += 1
                host_counts[host] += 1
                by_phase[phase][host] += 1
            elif host in LOCAL_HOSTS:
                local_requests += 1
            else:
                other_requests += 1
        else:
            other_requests += 1

    warnings = []
    declared = metadata.get('network_request_count')
    if isinstance(declared, int) and declared != all_requests:
        warnings.append(f'Event requests ({all_requests}) differ from metadata count ({declared}).')
    declared_hosts = metadata.get('external_request_hosts')
    if isinstance(declared_hosts, dict) and declared_hosts != dict(host_counts):
        warnings.append('Event external host counts differ from metadata external_request_hosts.')
    if not (folder / 'canaries.json').is_file():
        warnings.append('canaries.json missing; no canary metadata available.')
    status = metadata.get('status', 'UNKNOWN')
    return {
        'run_id': metadata.get('run_id', folder.name),
        'extension_slug': metadata.get('extension_slug', 'unknown'),
        'extension_name': metadata.get('extension_name'),
        'workflow_status': status,
        'stages_verified': metadata.get('stages_verified', []),
        'extension_load_requested': metadata.get('extension_load_requested', False),
        'extension_registration_verified': metadata.get('extension_registration_verified', False),
        'extension_activation_verified': metadata.get('extension_activation_verified', False),
        'service_worker_count': len(metadata.get('service_worker_urls_observed') or []),
        'request_count': all_requests,
        'http_request_count': http_requests,
        'local_request_count': local_requests,
        'external_request_count': external_requests,
        'other_request_count': other_requests,
        'external_unique_hosts': len(host_counts),
        'external_hosts': dict(sorted(host_counts.items(), key=lambda x: (-x[1], x[0]))),
        'external_hosts_by_phase': {p: dict(sorted(counts.items(), key=lambda x: (-x[1], x[0]))) for p, counts in by_phase.items()},
        'canary_transmission': 'NOT_ASSESSED',
        'canary_limitation': 'External request URL paths, query strings, headers, bodies, and response bodies are not retained by compatibility.py. No payload matching or privacy verdict is possible.',
        'attribution_limitation': 'Hosts are seen in the browser context, not proven to be caused by the extension. Phase assignment is approximate, based on the most recently started browser action.',
        'errors': errors,
        'warnings': warnings,
        'evidence_folder': str(folder),
    }


def escape_md(value):
    return str(value).replace('|', '\\|').replace('\n', ' ')


def report_md(runs, bad):
    lines = [
        '# Commercial Extension Activity Report', '',
        f'Generated (UTC): {datetime.now(timezone.utc).isoformat()}', '',
        '## Scope', '',
        'Analysis of saved Milestone 4 browser-context request metadata only. No new browsing or network capture was performed. '
        '**Observed requests are not confirmed extension-originated requests, and canary transmission was NOT ASSESSED.**', '',
        '| Extension | Run | Workflow | Registration evidence | Activation verified | All requests | External HTTP(S) requests | External hosts | Canary transmission |',
        '|---|---|---|---|---|---:|---:|---:|---|',
    ]
    for r in runs:
        lines.append('| ' + ' | '.join(map(escape_md, [
            r['extension_slug'], r['run_id'], r['workflow_status'],
            'yes' if r['extension_registration_verified'] else 'no',
            'yes' if r['extension_activation_verified'] else 'no',
            r['request_count'], r['external_request_count'], r['external_unique_hosts'],
            'NOT ASSESSED',
        ])) + ' |')
    lines += ['', '## Per-run external hosts', '']
    for r in runs:
        lines += [f"### {escape_md(r['extension_slug'])} — {escape_md(r['run_id'])}", '']
        if r['external_hosts']:
            lines += ['| Host | Observed requests |', '|---|---:|']
            for host, count in r['external_hosts'].items():
                lines.append(f'| {escape_md(host)} | {count} |')
        else:
            lines.append('No external HTTP(S) hosts recorded in the saved events.')
        lines += ['', 'External host counts by approximate browser-action phase:', '']
        if r['external_hosts_by_phase']:
            lines += ['| Phase | External requests |', '|---|---:|']
            for phase, hosts in r['external_hosts_by_phase'].items():
                lines.append(f'| {escape_md(phase)} | {sum(hosts.values())} |')
        else:
            lines.append('No external phase counts available.')
        if r['warnings']:
            lines += ['', '**Evidence warnings:** ' + '; '.join(map(escape_md, r['warnings']))]
        lines.append('')
    lines += [
        '## Interpretation limits', '',
        '- No-extension baseline has not been measured with this analyzer; raw counts are not an extension-risk ranking.',
        '- A service worker is registration evidence, not proof that the extension accessed the test page.',
        '- External paths, query parameters, headers, and bodies were intentionally omitted in Milestone 4 evidence; canary matching is not possible from these files.',
        '- Browser-context request observation may miss traffic from other processes or network layers. Coordinate packet/HAR capture and source attribution with Role C.',
        '- An observed host may serve routine update, initialization, or telemetry traffic; it does not prove exfiltration.',
        '- The phase breakdown is a coarse temporal grouping, not causal attribution.', '',
    ]
    if bad:
        lines += ['## Skipped or unreadable runs', '']
        lines.extend(f'- `{escape_md(item[0])}`: {escape_md(item[1])}' for item in bad)
        lines.append('')
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description='Summarize existing Milestone 4 compatibility observations; no privacy verdict.')
    parser.add_argument('--input', type=Path, default=ROOT / 'results' / 'compatibility', help='Directory holding compat_* run folders')
    parser.add_argument('--output', type=Path, default=ROOT / 'results' / 'activity_report', help='Output directory for summary files')
    parser.add_argument('--latest-only', action='store_true', help='Use only the latest directory per extension (lexically sorted by timestamp in run name)')
    args = parser.parse_args()
    if not args.input.is_dir():
        parser.error(f'Run directory not found: {args.input}')
    runs = []
    bad = []
    for folder in sorted(args.input.iterdir()):
        if not folder.is_dir() or not folder.name.startswith('compat_'):
            continue
        try:
            runs.append(analyze_run(folder))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            bad.append((str(folder), f'{type(exc).__name__}: {exc}'))
    if not runs:
        parser.error(f'No readable compatibility runs found in {args.input}')
    if args.latest_only:
        latest = {}
        for r in runs:
            # Run ID embeds UTC sortable timestamp, retaining the latest per extension.
            if r['extension_slug'] not in latest or r['run_id'] > latest[r['extension_slug']]['run_id']:
                latest[r['extension_slug']] = r
        runs = sorted(latest.values(), key=lambda r: r['extension_slug'])
    args.output.mkdir(parents=True, exist_ok=True)
    save_json(args.output / 'summary.json', {'schema_version': 1, 'created_at': datetime.now(timezone.utc).isoformat(), 'runs': runs, 'skipped_runs': [{'folder': f, 'error': e} for f, e in bad]})
    fields = ['extension_slug', 'run_id', 'workflow_status', 'extension_registration_verified', 'extension_activation_verified', 'service_worker_count', 'request_count', 'http_request_count', 'local_request_count', 'external_request_count', 'other_request_count', 'external_unique_hosts', 'canary_transmission', 'evidence_folder']
    with (args.output / 'summary.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for r in runs:
            writer.writerow({field: r.get(field) for field in fields})
    (args.output / 'report.md').write_text(report_md(runs, bad), encoding='utf-8')
    print(f'Analyzed {len(runs)} run(s); skipped {len(bad)} unreadable run(s).')
    for r in runs:
        print(f"{r['extension_slug'].upper()}: requests={r['request_count']} external={r['external_request_count']} hosts={r['external_unique_hosts']} canaries=NOT_ASSESSED")
        for warning in r['warnings']:
            print('  WARNING:', warning)
    print('Reports:', args.output.resolve())


if __name__ == '__main__':
    main()
