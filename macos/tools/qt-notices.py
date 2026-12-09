"""Write the third-party notices of the Qt libraries shipped in the PyQt6 wheels.

The wheels carry Qt's LGPL licence but not the notices of the third-party code
compiled into Qt (libpng, FreeType, HarfBuzz, ...) or Qt WebEngine's Chromium,
and Qt WebEngine has no chrome://credits page. This collects them from the exact
Qt release: every qt_attribution.json in the shipped Qt modules, and every
README.chromium of Qt WebEngine's Chromium snapshot that Chromium marks as
shipped, each with its licence files.

Run when the PyQt6-Qt6 version changes and commit the result:
licenses/qt-<version>-notices.txt. tools/package.py ships it and refuses to
package a different Qt version. Fetches only metadata and licence files with
sparse git checkouts in .cache/qt-notices (needs git and network access).
"""
import argparse
from importlib import metadata
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT.parent / '.cache' / 'qt-notices'
# Qt repositories of every Qt library the packaged app contains, on all platforms.
MODULES = ('qtbase', 'qtdeclarative', 'qtimageformats', 'qtmultimedia', 'qtpositioning',
           'qtquick3d', 'qtquick3dphysics', 'qtquicktimeline', 'qtremoteobjects', 'qtscxml',
           'qtsensors', 'qtserialport', 'qtshadertools', 'qtspeech', 'qtsvg', 'qtwebchannel',
           'qtwebengine', 'qtwebsockets')
LICENCE_NAMES = ('LICENSE', 'LICENSE.*', 'LICENSE-*', 'LICENCE*', 'COPYING*', 'NOTICE')
RULE = '=' * 78


def git(checkout, *args):
    return subprocess.run(['git', '-C', str(checkout), *args], check=True,
                          capture_output=True, text=True).stdout


def sparse(url, ref, name, patterns):
    """A blobless, depth-1 checkout of ref containing only files matching patterns."""
    checkout = CACHE / name
    if not (checkout / '.git').exists():
        checkout.mkdir(parents=True, exist_ok=True)
        git(checkout, 'init', '--quiet')
        git(checkout, 'fetch', '--quiet', '--depth', '1', '--filter=blob:none', url, ref)
        git(checkout, 'sparse-checkout', 'set', '--no-cone', *patterns)
        git(checkout, 'checkout', '--quiet', 'FETCH_HEAD')
    else:
        git(checkout, 'sparse-checkout', 'add', *patterns)
    return checkout


def need(checkout, paths):
    """Add files referenced by metadata to a sparse checkout."""
    missing = sorted({'/' + p.relative_to(checkout).as_posix() for p in paths if not p.exists()})
    for start in range(0, len(missing), 200):
        git(checkout, 'sparse-checkout', 'add', *[re.sub(r'([\[\]*?!])', r'\\\1', m) for m in missing[start:start + 200]])


def read(paths):
    return '\n\n'.join(p.read_text(errors='replace').strip() for p in paths)


def qt_entries(checkout, module):
    """Library code listed in the module's qt_attribution.json files."""
    entries, files = [], []
    for path in sorted(checkout.rglob('qt_attribution.json')):
        data = json.loads(path.read_text(), strict=False)  # some contain raw tabs
        for item in data if isinstance(data, list) else [data]:
            if 'libs' not in item.get('QtParts', ['libs']):
                continue
            names = item.get('LicenseFiles') or ([item['LicenseFile']] if item.get('LicenseFile') else [])
            licences = [Path(os.path.normpath(path.parent / name)) for name in names]
            if not licences:
                # Entries without a licence file name SPDX IDs; Qt keeps their texts in LICENSES/.
                ids = set(re.findall(r'[A-Za-z0-9.+-]+', item.get('LicenseId', ''))) - {'AND', 'OR', 'WITH'}
                licences = sorted(p for p in (checkout / 'LICENSES' / f'{i}.txt' for i in ids) if p.is_file())
            copyright = item.get('Copyright', '')
            entries.append({'name': f'{item.get("Name", item.get("Id"))} ({module})',
                            'version': item.get('Version', ''), 'url': item.get('Homepage', item.get('DownloadLocation', '')),
                            'licence': item.get('License', item.get('LicenseId', '')),
                            'copyright': '\n'.join(copyright) if isinstance(copyright, list) else copyright,
                            'files': licences})
            files += licences
    return entries, files


def chromium_entries(checkout):
    """Chromium itself and every component its README.chromium marks as shipped."""
    source = checkout / 'chromium'
    entries, files = [{'name': 'Chromium', 'url': 'https://www.chromium.org', 'licence': 'BSD-3-Clause',
                       'files': [source / 'LICENSE']}], []
    for readme in sorted(source.rglob('README.chromium')):
        for block in re.split(r'\n-{3,}\n', readme.read_text(errors='replace')):
            fields = {k.strip(): v.strip() for k, v in re.findall(r'^([A-Za-z ]+):[ \t]*(.*)$', block, re.M)}
            names = [n for n in re.split(r'\s*,\s*', fields.get('License File', '')) if n]
            if 'Name' not in fields or fields.get('Shipped', 'yes').lower() == 'no' or \
                    not names or any(n.upper() == 'NOT_SHIPPED' for n in names):
                continue
            licences = [source / n[2:] if n.startswith('//') else readme.parent / n for n in names]
            entries.append({'name': fields['Name'], 'version': fields.get('Version', ''),
                            'url': fields.get('URL', ''), 'licence': fields.get('License', ''), 'files': licences})
            files += licences
    return entries, files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', default=metadata.version('PyQt6-Qt6'), help='Qt version (default: installed PyQt6-Qt6)')
    args = parser.parse_args()
    ref = f'refs/tags/v{args.version}'
    sections = []
    for module in MODULES:
        checkout = sparse(f'https://github.com/qt/{module}.git', ref, f'{module}-{args.version}',
                          ['qt_attribution.json', '/LICENSES/'])
        entries, files = qt_entries(checkout, module)
        need(checkout, files)
        sections += entries
        if module == 'qtwebengine':
            commit = git(checkout, 'ls-tree', 'FETCH_HEAD', 'src/3rdparty').split()[2]
            chromium = sparse('https://github.com/qt/qtwebengine-chromium.git', commit,
                              f'chromium-{commit[:12]}', ['README.chromium', *LICENCE_NAMES])
            entries, files = chromium_entries(chromium)
            need(chromium, files)
            sections += entries
    kept, skipped, seen = [], [], set()
    for entry in sections:
        if not all(p.is_file() for p in entry['files']):
            skipped.append(entry['name'])  # Qt removed this code from its source release.
            continue
        text = read(entry['files'])
        key = (entry['name'], text)
        if key not in seen:
            seen.add(key)
            kept.append((entry, text))
    out = [f'Qt {args.version}: third-party notices', '',
           'Notices for the third-party code inside the Qt libraries that Orbit Play ships',
           '(the PyQt6-Qt6 and PyQt6-WebEngine-Qt6 wheels), including Qt WebEngine\'s',
           f'Chromium ({commit}). Qt itself is LGPL-3.0; see the wheels\' LICENSE.',
           'Generated by app/tools/qt-notices.py from Qt\'s qt_attribution.json files and',
           'Chromium\'s README.chromium metadata.', '']
    for entry, text in kept:
        heading = ' '.join(filter(None, (entry['name'], entry.get('version'))))
        out += [RULE, heading, *filter(None, (entry.get('url'), entry['licence'] and f'License: {entry["licence"]}',
                                              entry.get('copyright'))), '', text, '']
    target = ROOT / 'licenses' / f'qt-{args.version}-notices.txt'
    target.parent.mkdir(exist_ok=True)
    target.write_text('\n'.join(out))
    print(f'{target.relative_to(ROOT)}: {len(kept)} components, {target.stat().st_size / 1e6:.1f} MB; '
          f'{len(skipped)} without licence files in Qt\'s source skipped')


if __name__ == '__main__':
    main()
