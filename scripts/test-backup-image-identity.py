#!/usr/bin/env python3
"""Check exported image configuration, source revision and layer identity."""
import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
from unittest.mock import patch

import t4panel_backup_image_identity as identity

TESTED = 'sha256:' + 'b' * 64
REVISION = 'c' * 40


def make_archive(path, config, *, bad_name=False):
    raw = json.dumps(config, separators=(',', ':')).encode()
    digest = hashlib.sha256(raw).hexdigest()
    name = 'blobs/sha256/' + ('0' * 64 if bad_name else digest)
    manifest = json.dumps([{'Config': name, 'Layers': []}]).encode()
    with tarfile.open(path, 'w:gz') as archive:
        for entry, content in (('manifest.json', manifest), (name, raw)):
            info = tarfile.TarInfo(entry)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return 'sha256:' + digest


def reject(action):
    try:
        action()
    except (ValueError, KeyError):
        return
    raise AssertionError('unmatched image was accepted')


def exercise(root):
    labels = {'org.opencontainers.image.revision': REVISION}
    config = {'config': {'Labels': labels}, 'rootfs': {'diff_ids': ['sha256:' + 'd' * 64]}}
    archive = root / 'image.tar.gz'
    expected = make_archive(archive, config)
    image = {'Id': TESTED, 'Os': 'linux', 'Architecture': 'amd64',
             'Config': {'Labels': labels}, 'RootFS': {'Layers': config['rootfs']['diff_ids']}}
    with patch.object(identity, 'inspect', return_value=image):
        assert identity.identify(archive, TESTED, REVISION) == expected
        reject(lambda: identity.identify(archive, TESTED, 'e' * 40))
        image['RootFS'] = {'Layers': []}
        reject(lambda: identity.identify(archive, TESTED, REVISION))
        image['RootFS'] = {'Layers': config['rootfs']['diff_ids']}
        make_archive(archive, config, bad_name=True)
        reject(lambda: identity.identify(archive, TESTED, REVISION))


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='t4panel-image-id-') as name:
        exercise(Path(name))
    print('exported verifier image identity passed')
