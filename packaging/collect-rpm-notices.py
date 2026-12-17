#!/usr/bin/env python3
"""Collect installed RPM license files as review leads for the audited AppImage."""
import argparse
import hashlib
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = ROOT / 'packaging/BUNDLED-INVENTORY.txt'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def parse_inventory(text):
    match = re.search(r'^Artifact SHA-256: ([0-9a-f]{64})$', text, re.MULTILINE)
    if not match:
        raise ValueError('inventory has no artifact SHA-256')
    section = text.split('RPM-MATCHED BUNDLED FILES (owner | epoch:version-release.arch | RPM license)', 1)[1]
    section = section.split('\nPROJECT FILES MATCHING', 1)[0]
    packages = []
    for name, version, license_text, count in re.findall(
            r'^([^\s|]+) \| ([^\s|]+) \| (.+) \[(\d+) files\]$', section, re.MULTILINE):
        packages.append((name, version, license_text, int(count)))
    if not packages:
        raise ValueError('inventory has no RPM packages')
    return match.group(1), packages


def rpm(*args):
    return subprocess.run(['rpm', *args], text=True, capture_output=True, check=True).stdout


def collect(image, output, inventory=INVENTORY):
    expected, packages = parse_inventory(inventory.read_text())
    actual = digest(image)
    if actual != expected:
        raise ValueError('artifact hash does not match the inventory; do not reuse this audit for another build')
    output.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(inventory, output / 'BUNDLED-INVENTORY.txt')
    report = ['LOCAL REVIEW MATERIAL — NOT COMPLETE NOTICES OR DISTRIBUTION CLEARANCE',
              f'Artifact SHA-256: {actual}',
              'Inventory matches are historical, not revalidated here. RPM metadata and license files',
              'are from the current host; matching versions do not establish binary provenance.',
              'Source RPM names and upstream URLs are leads only, not corresponding source or an offer.',
              'Runtime origin/license/components remain unknown. See BUNDLED-INVENTORY.txt.',
              'Review vendored code, all applicable license texts and notices, source and modifications,',
              'build/installation information and replacement/relinking requirements before distribution.',
              'No license or source materials are automatically added to the AppImage.', '']
    missing = 0
    for name, version, license_text, count in packages:
        report.append(f'{name} | {version} | {license_text} | {count} inventoried files')
        try:
            query = f'{name}.{version.rsplit(".", 1)[-1]}'
            info = rpm('-q', '--qf', '%{EPOCHNUM}:%{VERSION}-%{RELEASE}.%{ARCH}\n%{SOURCERPM}\n%{URL}\n', query).splitlines()
            if len(info) != 3 or info[0] != version:
                raise ValueError(f'installed RPM differs: {info!r}')
            report.extend((f'  Source RPM (unverified lead): {info[1]}', f'  Upstream URL: {info[2]}'))
            paths = rpm('-qL', query).splitlines()
            copied = 0
            for raw in sorted(paths):
                source = Path(raw)
                if not source.is_absolute() or not source.is_file():
                    report.append(f'  Missing/non-file license path: {raw}')
                    missing += 1
                    continue
                dest = output / 'rpm-licenses' / name / raw.lstrip('/')
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, dest)
                report.append(f'  License file: {dest.relative_to(output)} | SHA-256 {digest(dest)}')
                copied += 1
            if not copied:
                report.append('  No installed RPM license files found; review manually.')
                missing += 1
        except (subprocess.CalledProcessError, ValueError, OSError) as exc:
            report.append(f'  UNRESOLVED: {exc}')
            missing += 1
        report.append('')
    (output / 'REVIEW.txt').write_text('\n'.join(report) + '\n')
    print(f'Collected review material for {len(packages)} RPMs in {output}; {missing} missing or unresolved items.')
    return missing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('output', type=Path, help='new directory for local review material')
    parser.add_argument('--inventory', type=Path, default=INVENTORY,
                        help='artifact-specific bundled inventory (default: original beta inventory)')
    args = parser.parse_args()
    try:
        collect(args.image, args.output, args.inventory)
    except (ValueError, OSError, IndexError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
