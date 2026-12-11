#!/usr/bin/env python3
"""Match an exported Docker image configuration to the tested image."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tarfile

HASH = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)
REVISION = re.compile(r'[0-9a-f]{40}\Z', re.ASCII)
LIMIT = 1024 * 1024


def contents(archive, name):
    matches = [item for item in archive.getmembers() if item.name == name]
    if len(matches) != 1 or not matches[0].isfile() or not 0 < matches[0].size <= LIMIT:
        raise ValueError('invalid image archive metadata')
    source = archive.extractfile(matches[0])
    if source is None:
        raise ValueError('image metadata cannot be read')
    data = source.read(LIMIT + 1)
    if len(data) != matches[0].size:
        raise ValueError('image metadata size changed')
    return data


def config_identity(archive_path):
    with tarfile.open(Path(archive_path), 'r:gz') as archive:
        manifest = json.loads(contents(archive, 'manifest.json'))
        if not isinstance(manifest, list) or len(manifest) != 1 or not isinstance(manifest[0], dict):
            raise ValueError('expected exactly one exported image')
        name = manifest[0].get('Config')
        if not isinstance(name, str):
            raise ValueError('missing image configuration')
        digest = name.removeprefix('blobs/sha256/') if name.startswith('blobs/sha256/') else name.removesuffix('.json')
        if not HASH.fullmatch(digest) or name not in ('blobs/sha256/' + digest, digest + '.json'):
            raise ValueError('invalid image configuration path')
        raw = contents(archive, name)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('image configuration digest mismatch')
    return 'sha256:' + digest, json.loads(raw)


def inspect(image):
    result = subprocess.run(['/usr/bin/docker', 'image', 'inspect', image], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=30)
    value = json.loads(result.stdout)
    if not isinstance(value, list) or len(value) != 1:
        raise ValueError('tested image cannot be inspected')
    return value[0]


def identify(archive, tested, revision):
    if not isinstance(tested, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', tested, re.ASCII):
        raise ValueError('invalid tested image identity')
    if not isinstance(revision, str) or not REVISION.fullmatch(revision):
        raise ValueError('invalid source revision')
    identity, config = config_identity(archive)
    image = inspect(tested)
    labels = config.get('config', {}).get('Labels', {})
    if (image.get('Id') != tested or image.get('Os') != 'linux' or image.get('Architecture') != 'amd64'
            or labels.get('org.opencontainers.image.revision') != revision
            or image.get('Config', {}).get('Labels', {}) != labels
            or image.get('RootFS', {}).get('Layers') != config.get('rootfs', {}).get('diff_ids')):
        raise ValueError('exported image differs from the tested image')
    return identity
