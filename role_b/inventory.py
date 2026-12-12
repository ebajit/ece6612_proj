#!/usr/bin/env python3
"""Read-only inventory of the seven installed Chrome extensions."""
import argparse
import csv
import json
from pathlib import Path

EXTENSIONS = {
    'honey': ('PayPal Honey', 'bmnlcjabgnpnenekpadlanbbkooimhnj'),
    'rakuten': ('Rakuten', 'chhjbpecpncaggjpdakmflnfcopglcmi'),
    'capital_one': ('Capital One Shopping', 'nenlahapcbofgnanklpelkaejcehkggg'),
    'retailmenot': ('RetailMeNot Deal Finder', 'jjfblogammkiefalfpafidabbnamoknm'),
    'student_beans': ('Student Beans', 'pdmhehfogekmpmdoemhabjpaiadagpgp'),
    'camelizer': ('The Camelizer', 'ghnomdcacenbmilgjigehppbamfndblo'),
    'keepa': ('Keepa', 'neebplgakaahbhdphmkckjjcegoiijjo'),
}


def inventory(root):
    records = []
    for slug, (name, ext_id) in EXTENSIONS.items():
        base = root / ext_id
        manifests = sorted(base.glob('*/manifest.json')) if base.is_dir() else []
        if not manifests:
            records.append(dict(slug=slug, name=name, original_id=ext_id,
                                version='', manifest_version='', path='', status='NOT_FOUND',
                                permissions='', host_permissions='', content_matches='', background=''))
            continue
        for path in manifests:
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                scripts = data.get('content_scripts', [])
                matches = sorted(set(x for script in scripts for x in script.get('matches', [])))
                background = data.get('background', {})
                records.append(dict(
                    slug=slug, name=name, original_id=ext_id,
                    version=data.get('version', path.parent.name),
                    manifest_version=data.get('manifest_version', ''),
                    path=str(path.parent.resolve()), status='FOUND',
                    permissions=json.dumps(data.get('permissions', [])),
                    host_permissions=json.dumps(data.get('host_permissions', [])),
                    content_matches=json.dumps(matches),
                    background=json.dumps(background),
                ))
            except (OSError, ValueError) as exc:
                records.append(dict(slug=slug, name=name, original_id=ext_id,
                                    version=path.parent.name, manifest_version='',
                                    path=str(path.parent.resolve()), status=f'INVALID_MANIFEST: {exc}',
                                    permissions='', host_permissions='', content_matches='', background=''))
    return records


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--chrome-profile', type=Path,
                        default=Path.home() / '.config/google-chrome/Profile 1')
    parser.add_argument('--output', type=Path, default=Path('results/inventory.csv'))
    args = parser.parse_args()
    root = args.chrome_profile.expanduser() / 'Extensions'
    print(f'Checking: {root}')
    records = inventory(root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('w', newline='', encoding='utf-8') as out:
        writer = csv.DictWriter(out, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    for record in records:
        print(f"{record['slug']:15} {record['status']:18} v{str(record['version']):12} MV{record['manifest_version']}  {record['path']}")
    print(f'Wrote {args.output}')


if __name__ == '__main__':
    main()
