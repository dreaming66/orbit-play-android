"""Optional check for a newer Orbit Play release.

At most once a day the app asks GitHub's public releases API for the latest
published (non-prerelease) version. The request carries no console, account or
pairing data; turning the check off stops it entirely.
"""
import json
import re
import urllib.request

from . import __version__

REPOSITORY = 'saawant12/orbit-play-ps5'
LATEST = f'https://api.github.com/repos/{REPOSITORY}/releases/latest'
INTERVAL = 24 * 3600
VERSION = re.compile(r'([0-9]+)\.([0-9]+)\.([0-9]+)(?:-(alpha|beta|rc)\.([0-9]+))?')
STAGES = {'alpha': 0, 'beta': 1, 'rc': 2, None: 3}


def parse(version):
    """An orderable key for a product version, or None if it isn't one."""
    match = VERSION.fullmatch(version) if isinstance(version, str) and len(version) <= 48 else None
    if not match:
        return None
    major, minor, patch, stage, number = match.groups()
    return int(major), int(minor), int(patch), STAGES[stage], int(number or 0)


def newer(candidate, current=__version__):
    candidate, current = parse(candidate), parse(current)
    return candidate is not None and current is not None and candidate > current


def release_page(version):
    if parse(version) is None:
        raise ValueError('Invalid version')
    return f'https://github.com/{REPOSITORY}/releases/tag/v{version}'


def fetch_latest(timeout=10):
    """The latest published version, from its release tag."""
    request = urllib.request.Request(LATEST, headers={
        'Accept': 'application/vnd.github+json', 'User-Agent': f'Orbit-Play/{__version__}'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read(512 * 1024))
    tag = data.get('tag_name') if isinstance(data, dict) else None
    if not isinstance(tag, str) or not tag.startswith('v') or parse(tag[1:]) is None:
        raise ValueError('Unexpected release data')
    return tag[1:]
