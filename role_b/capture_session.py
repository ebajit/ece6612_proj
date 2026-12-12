"""Guide a synchronized Role B / Role C experiment; does NOT capture or inspect traffic.

Drop beside runner.py and evidence_bridge.py in the extension harness.
Only synthetic test-site data should be used. A control PASS is not proof that Role C
captured packets; Role C must independently attest capture coverage and analysis.
"""
import argparse
import json
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
BASE_URL = 'http://127.0.0.1:8765/'


def utc():
    return datetime.now(timezone.utc).isoformat()


def latest_added(before, directory):
    return sorted((p for p in directory.iterdir() if p.is_dir() and p.resolve() not in before),
                  key=lambda p: p.stat().st_mtime) if directory.is_dir() else []


def ensure_server():
    try:
        with urlopen(BASE_URL, timeout=3) as result:
            if result.status != 200 or b'Security Test Store' not in result.read():
                raise RuntimeError('Test site not recognized')
    except Exception as e:
        raise RuntimeError('Start test_site/server.py first') from e


def assess_control(meta, kind):
    expected = 4 if kind == 'positive' else 0
    return (meta.get('status') == 'PASS' and meta.get('control') == kind
            and meta.get('observed_receiver_events') == expected
            and meta.get('extension_activation_verified') is True
            and len(meta.get('stages_verified', [])) == 4)


def assess_commercial(handoff):
    return (handoff.get('handoff_status') == 'READY_FOR_INDEPENDENT_CAPTURE_CORRELATION'
            and handoff.get('browser_workflow', {}).get('all_stages_verified') is True
            and handoff.get('extension_registration_observed') is True)


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def session_step(label, argv, output_dir, session_root, root_results):
    print(f'\n===== {label.upper()} =====')
    print('Tell Role C which condition will run. Start and confirm their independent capture')
    print('on this *same browser session*, covering its entire launch and navigation.')
    print('Do not enter real credentials or use personal profiles.')
    input('Press Enter ONLY AFTER Role C confirms capture has started... ')
    started = utc()
    before = {p.resolve() for p in root_results.iterdir() if p.is_dir()} if root_results.is_dir() else set()
    proc = subprocess.run(argv, cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    finished = utc()
    print(proc.stdout)
    print('Ask Role C to stop capture now and save it with this condition name.')
    input('Press Enter after Role C has stopped the capture... ')
    folders = latest_added(before, root_results)
    step = {'condition': label, 'browser_command': argv, 'browser_started_prompt_confirmed_at_utc': started,
            'browser_process_finished_at_utc': finished,
            'browser_process_exit_code': proc.returncode, 'candidate_evidence_dirs': [str(p) for p in folders],
            'role_c_capture_independently_verified': False,
            'role_c_capture_file': None,
            'role_c_capture_start_utc': None,
            'role_c_capture_end_utc': None,
            'role_c_payload_analysis': 'NOT_ASSESSED',
            'role_c_request_attribution': 'NOT_ASSESSED'}
    (session_root / f'{label}.console.txt').write_text(proc.stdout, encoding='utf-8')
    if len(folders) != 1:
        step['role_b_status'] = 'INCONCLUSIVE'
        step['reason'] = 'Expected exactly one new evidence directory; investigate manually.'
    elif label in ('positive', 'negative'):
        meta_path = folders[0] / 'metadata.json'
        meta = json.loads(meta_path.read_text(encoding='utf-8')) if meta_path.is_file() else {}
        step['run_id'] = meta.get('run_id')
        step['role_b_status'] = 'PASS' if assess_control(meta, label) and proc.returncode == 0 else 'INCONCLUSIVE'
        step['receiver_events'] = meta.get('observed_receiver_events')
        step['source_metadata'] = str(meta_path)
    else:
        handoff_path = folders[0] / 'role_c_handoff.json'
        handoff = json.loads(handoff_path.read_text(encoding='utf-8')) if handoff_path.is_file() else {}
        step['run_id'] = handoff.get('run_id')
        step['role_b_status'] = ('PASS' if assess_commercial(handoff) and proc.returncode == 0
                                 else 'INCONCLUSIVE')
        step['source_handoff'] = str(handoff_path)
    save(session_root / f'{label}.json', step)
    print(f'Role B: {step["role_b_status"]}; Role C: CAPTURE NOT YET INDEPENDENTLY VERIFIED')
    return step


def main():
    parser = argparse.ArgumentParser(description='Guide synchronized controls + commercial extension capture')
    parser.add_argument('--extension', choices=['student_beans', 'honey', 'capital_one', 'rakuten', 'retailmenot'],
                        default='student_beans')
    parser.add_argument('--inventory', type=Path, default=Path('results/inventory.csv'))
    parser.add_argument('--pause-ms', type=int, default=1500)
    args = parser.parse_args()
    if not 0 <= args.pause_ms <= 10000:
        parser.error('--pause-ms must be 0..10000')
    for name in ('runner.py', 'evidence_bridge.py', 'runtime_activation.py'):
        if not (ROOT / name).is_file():
            parser.error(f'Missing {name}: place this script in the project root')
    inv = args.inventory if args.inventory.is_absolute() else ROOT / args.inventory
    if not inv.is_file():
        parser.error(f'Inventory missing: {inv}')
    ensure_server()
    session_root = ROOT / 'results' / 'capture_sessions' / f'session_{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}_{uuid.uuid4().hex[:8]}'
    session_root.mkdir(parents=True)
    steps = []
    configs = [
        ('positive', [sys.executable, 'runner.py', '--control', 'positive'], ROOT / 'results' / 'runs'),
        ('negative', [sys.executable, 'runner.py', '--control', 'negative'], ROOT / 'results' / 'runs'),
        (args.extension, [sys.executable, 'evidence_bridge.py', '--extension', args.extension,
                          '--inventory', str(inv), '--pause-ms', str(args.pause_ms)],
         ROOT / 'results' / 'runtime_activation')]
    print('SYNCHRONIZED CAPTURE: Three distinct Role C capture files are required.')
    print('Do not reuse previous traces, even if the canary names look similar.')
    try:
        for label, cmd, evidence_dir in configs:
            steps.append(session_step(label, cmd, evidence_dir, session_root, evidence_dir))
    except (KeyboardInterrupt, EOFError):
        print('\nSession interrupted; existing evidence preserved.')
    finally:
        save(session_root / 'session_manifest.json', {
            'schema_version': '1', 'generated_at_utc': utc(), 'extension': args.extension,
            'warning': 'No role C traffic was captured or verified by this script.',
            'role_c_capture_status': 'AWAITING_INDEPENDENT_VALIDATION',
            'steps': steps,
        })
        print('\nSESSION:', session_root / 'session_manifest.json')
        print('Role C must provide capture files and independently demonstrate detection of positive control,')
        print('non-detection in negative control, temporal overlap, and coverage of extension/background traffic.')

if __name__ == '__main__':
    main()
