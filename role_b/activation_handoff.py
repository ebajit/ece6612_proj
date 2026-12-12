#!/usr/bin/env python3
"""Milestone 9: conservative extension capability + Milestone 8 evidence handoff.

Reads local inventory and saved evidence only. No browsing, network access,
request-body inspection, or proof of execution. Standard library only.
"""
import argparse
import csv
import fnmatch
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
CASES = ('baseline_shopping', 'extension_idle', 'extension_shopping')
LOCAL_HOSTS = {'localhost', '127.0.0.1', '::1'}


def load_json(path):
    with path.open(encoding='utf-8-sig') as handle:
        return json.load(handle)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def match_pattern(pattern, url):
    """Conservative subset of Chrome match patterns. None = unknown.

    Chrome supports additional URL-pattern semantics and dynamic registration;
    absence of a match here MUST NOT imply non-access.
    """
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        return None
    if pattern == '<all_urls>':
        return True
    if '://' not in pattern:
        return None
    scheme, remainder = pattern.split('://', 1)
    if '/' not in remainder:
        return None
    host_pat, path_rest = remainder.split('/', 1)
    if scheme not in ('*', 'http', 'https'):
        return None
    if scheme != '*' and scheme != parts.scheme:
        return False
    host = parts.hostname.lower()
    hp = host_pat.lower()
    if hp == '*':
        host_ok = True
    elif hp.startswith('*.'):
        suffix = hp[2:]
        host_ok = host == suffix or host.endswith('.' + suffix)
    elif '*' in hp:
        return None
    else:
        host_ok = hp == host
    if not host_ok:
        return False
    path_glob = '/' + path_rest
    target = (parts.path or '/') + ('?' + parts.query if parts.query else '')
    return fnmatch.fnmatchcase(target, path_glob)


def manifest_analysis(manifest, local_url):
    scripts = manifest.get('content_scripts', [])
    results = []
    for idx, script in enumerate(scripts):
        patterns = script.get('matches', [])
        excludes = script.get('exclude_matches', [])
        checks = [match_pattern(p, local_url) for p in patterns]
        excluded = [match_pattern(p, local_url) for p in excludes]
        # Pattern with a match and no known exclude is a declared static match.
        if any(x is True for x in checks) and not any(x is True for x in excluded):
            outcome = 'DECLARED_STATIC_MATCH_POSSIBLE' if None not in excluded else 'UNCERTAIN_EXCLUSIONS'
        elif any(x is True for x in excluded):
            outcome = 'EXCLUDED_BY_DECLARED_PATTERN'
        elif None in checks or None in excluded:
            outcome = 'UNKNOWN'
        else:
            outcome = 'NO_DECLARED_STATIC_MATCH'
        if script.get('include_globs') or script.get('exclude_globs'):
            if outcome == 'DECLARED_STATIC_MATCH_POSSIBLE':
                outcome = 'UNKNOWN_ADDITIONAL_GLOBS'
        results.append({'index': idx, 'matches': patterns, 'exclude_matches': excludes,
                        'run_at': script.get('run_at', 'document_idle'),
                        'all_frames': script.get('all_frames', False),
                        'js_files': len(script.get('js', [])),
                        'match_assessment': outcome})
    permissions = manifest.get('permissions', [])
    hosts = manifest.get('host_permissions', [])
    if not isinstance(permissions, list):
        permissions = []
    if not isinstance(hosts, list):
        hosts = []
    return {
        'manifest_version': manifest.get('manifest_version'),
        'version': manifest.get('version'),
        'permissions': permissions,
        'host_permissions': hosts,
        'optional_host_permissions': manifest.get('optional_host_permissions', []),
        'content_scripts': results,
        'dynamic_injection_possible': 'scripting' in permissions or 'tabs' in permissions,
        'has_declarative_content_rules': 'declarativeContent' in permissions,
        'scope_conclusion': 'CAPABILITY_ONLY_NOT_EXECUTION',
        'scope_note': 'Static patterns cannot rule out dynamic injection, registered scripts, redirects, or other execution paths.'
    }


def scrub_url(url):
    """Defensively remove remote paths, queries, userinfo, and fragments."""
    parts = urlsplit(url or '')
    if parts.scheme in ('http', 'https'):
        if parts.hostname in LOCAL_HOSTS:
            return f'{parts.scheme}://{parts.hostname}:{parts.port}' if parts.port else f'{parts.scheme}://{parts.hostname}'
        return f'{parts.scheme}://{parts.hostname or "unknown"}/[redacted]'
    if parts.scheme == 'chrome-extension':
        return f'chrome-extension://{parts.hostname or "unknown"}/[redacted]'
    return (parts.scheme or 'unknown') + ':[redacted]'


def evidence_analysis(folder):
    meta = load_json(folder / 'metadata.json')
    events = load_json(folder / 'events.json')
    pages = []
    requests = []
    stages = []
    for event in events:
        typ = event.get('event')
        if typ in ('page_created', 'page_navigated', 'page_closed'):
            pages.append({'event': typ, 'timestamp': event.get('timestamp'),
                          'seconds_since_window_start': event.get('seconds_since_window_start'),
                          'kind': event.get('kind', 'unknown'),
                          'url_redacted': scrub_url(event.get('url', '')) if typ != 'page_closed' else None})
        elif typ == 'request_metadata':
            requests.append(event)
        elif typ in ('stage_started', 'stage_verified'):
            stages.append({'event': typ, 'stage': event.get('stage'), 'timestamp': event.get('timestamp')})
    external = Counter(e.get('host', '') for e in requests if e.get('scheme') in ('http', 'https')
                       and e.get('host') not in LOCAL_HOSTS and e.get('host'))
    return {
        'run_id': meta.get('run_id'), 'case': meta.get('case'), 'status': meta.get('status'),
        'extension_slug': meta.get('extension_slug'),
        'browser_version': meta.get('browser_version'),
        'started_at': meta.get('started_at'), 'finished_at': meta.get('finished_at'),
        'actual_window_seconds': meta.get('actual_window_seconds'),
        'registration_observed': bool(meta.get('registration_observed', False)),
        'extension_activation_verified': bool(meta.get('extension_activation_verified', False)),
        'feature_activation': meta.get('extension_feature_activation', 'UNVERIFIED'),
        'stages_verified': meta.get('stages_verified', []),
        'stage_events': stages, 'page_events': pages,
        'request_count': len(requests),
        'request_frame_hints': dict(sorted(Counter(e.get('frame_hint', 'unknown') for e in requests).items())),
        'external_request_hosts': dict(sorted(external.items())),
        'canary_transmission': 'NOT_ASSESSED',
        'evidence_path': str(folder),
    }


def latest_cases(base, slug):
    found = {}
    for folder in base.glob('m8_*'):
        if not folder.is_dir() or not (folder / 'metadata.json').is_file() or not (folder / 'events.json').is_file():
            continue
        try:
            meta = load_json(folder / 'metadata.json')
        except (ValueError, OSError):
            continue
        case = meta.get('case')
        if case not in CASES:
            continue
        if case != 'baseline_shopping' and meta.get('extension_slug') != slug:
            continue
        if case not in found or folder.name > found[case].name:
            found[case] = folder
    return found


def markdown_report(data):
    lines = ['# Milestone 9 — Extension activation and evidence handoff', '',
             f"Extension: **{data['extension_slug']}**", '',
             f"Evidence status: **{data['overall_status']}**", '',
             '## Declared capabilities (not proof of execution)', '',
             f"Manifest version: {data['manifest']['manifest_version']}; extension version: {data['manifest']['version']}", '',
             f"Permissions: {', '.join(map(str, data['manifest']['permissions'])) or '(none)'}", '',
             f"Host permissions: {', '.join(map(str, data['manifest']['host_permissions'])) or '(none)'}", '',
             '| Static script | Localhost matching assessment |', '|---|---|']
    for s in data['manifest']['content_scripts']:
        lines.append(f"| {s['index']} | {s['match_assessment']} |")
    if not data['manifest']['content_scripts']:
        lines.append('| None declared | Dynamic execution remains possible |')
    lines += ['', '## Observed runs', '',
              '| Case | Status | Registered worker | Feature activation | Requests | External hosts |',
              '|---|---|---|---|---:|---:|']
    for case in CASES:
        run = data['runs'].get(case)
        if run is None:
            lines.append(f'| {case} | MISSING | — | — | — | — |')
        else:
            lines.append(f"| {case} | {run['status']} | {run['registration_observed']} | {run['feature_activation']} | {run['request_count']} | {len(run['external_request_hosts'])} |")
    lines.extend(['', '## Observed external/extension pages (redacted URLs)', ''])
    for case in CASES:
        run = data['runs'].get(case)
        if not run:
            continue
        noted = [p for p in run['page_events'] if p.get('kind') in ('external_page','extension_page')]
        lines.append(f'- **{case}:** {len(noted)} page events')
        for item in noted[:12]:
            lines.append(f"  - {item['event']} {item['kind']}: `{item['url_redacted']}`")
        if len(noted) > 12:
            lines.append(f'  - ... {len(noted)-12} more events in JSON')
    lines.extend(['', '## Handoff for independent network analysis', '',
                  'Use the run IDs, stage timestamps, and synthetic canaries from the paired run directories to align independent captures. The report excludes URL paths, headers, and bodies.',
                  '', 'Questions Role C can evaluate (only with complete permitted captures):',
                  '- Does a synthetic value appear in a request destination, body, or header?',
                  '- Does the request originate from extension-owned execution rather than an onboarding page?',
                  '- Are initiator/context and timing consistent with the relevant shopping stage?',
                  '', '## Interpretation limits', '',
                  '- Manifest matches only indicate **possible** static content-script scope, not execution.',
                  '- Runtime-registered scripts or other injection paths may not appear in manifest content_scripts.',
                  '- Page/frame request hints are not authoritative request initiators.',
                  '- Automatically opened external pages can independently generate substantial third-party traffic.',
                  '- No payload capture or canary matching was performed here; exfiltration is **NOT ASSESSED**.',
                  '- The selected newest runs may not belong to a single matched experiment; use per-run IDs when correlating.',
                  '- Do not use this report to claim an extension is safe or that it exfiltrated personal information.', ''])
    return '\n'.join(lines)


def run(args):
    inventory = args.inventory
    if not inventory.is_file():
        raise RuntimeError(f'Missing inventory file: {inventory}')
    with inventory.open(newline='', encoding='utf-8-sig') as f:
        records = [r for r in csv.DictReader(f) if r.get('slug') == args.extension and r.get('status') == 'FOUND']
    if not records:
        raise RuntimeError(f'No FOUND inventory row for {args.extension}')
    row = records[-1]
    manifest_path = Path(row.get('path', '')) / 'manifest.json'
    if not manifest_path.is_file():
        raise RuntimeError(f'Manifest file not found: {manifest_path}')
    manifest = manifest_analysis(load_json(manifest_path), args.site_url)
    paths = latest_cases(args.probe_root, args.extension)
    runs = {case: evidence_analysis(path) for case, path in paths.items()}
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    status = 'EVIDENCE_SUMMARIZED_ACTIVATION_UNVERIFIED' if len(runs) == 3 else 'PARTIAL_EVIDENCE'
    result = {'schema_version': 'milestone9-v1', 'generated_at_utc': datetime.now(timezone.utc).isoformat(),
              'extension_slug': args.extension, 'extension_id_from_inventory': row.get('original_id'),
              'site_url': args.site_url, 'overall_status': status,
              'manifest': manifest, 'runs': runs,
              'canary_assessment': 'NOT_ASSESSED', 'security_verdict': 'NONE',
              'required_evidence_for_exfiltration_claim': 'Request-level payload plus initiator/context analysis'}
    write_json(output / 'handoff.json', result)
    (output / 'report.md').write_text(markdown_report(result), encoding='utf-8')
    with (output / 'stage_timeline.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=('case','run_id','event','stage','timestamp'))
        writer.writeheader()
        for case, run_data in runs.items():
            for ev in run_data['stage_events']:
                writer.writerow({'case': case, 'run_id': run_data['run_id'], **ev})
    print(f"{args.extension.upper()}: {status} | cases={len(runs)}/3 | static_scripts={len(manifest['content_scripts'])}")
    for case in CASES:
        if case in runs:
            r = runs[case]
            print(f"  {case}: {r['status']} | external_hosts={len(r['external_request_hosts'])} | page_events={len(r['page_events'])}")
        else:
            print(f'  {case}: MISSING')
    print('Activation: UNVERIFIED | Canary transmission: NOT_ASSESSED')
    print('Report:', output / 'report.md')
    return 0 if len(runs) == 3 else 2


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--extension', default='retailmenot')
    p.add_argument('--inventory', type=Path, default=ROOT / 'results' / 'inventory.csv')
    p.add_argument('--probe-root', type=Path, default=ROOT / 'results' / 'activation_probe')
    p.add_argument('--site-url', default='http://127.0.0.1:8765/checkout')
    p.add_argument('--output', type=Path, default=ROOT / 'results' / 'activation_handoff' / 'retailmenot')
    args = p.parse_args()
    try:
        return run(args)
    except (RuntimeError, ValueError, OSError, json.JSONDecodeError) as e:
        p.exit(2, f'ERROR: {e}\n')


if __name__ == '__main__':
    raise SystemExit(main())
