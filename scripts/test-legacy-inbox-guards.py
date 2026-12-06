#!/usr/bin/env python3
"""Reject unsafe or unverifiable offline legacy webhook snapshots."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from t4panel_legacy_inbox_auth import sign_snapshot
import t4panel_legacy_inbox_scan as scanner

SPEC = importlib.util.spec_from_file_location('legacy_fixture', Path(__file__).with_name('test-legacy-inbox-import.py'))
FILES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FILES)


def sign(root):
    return sign_snapshot(FILES.BOT, FILES.OPERATION, FILES.EPOCH, FILES.KEY, root)


def test_invalid_files(snapshot):
    pending = snapshot / 'pending'
    invalid = pending / 'sha256-123.json'
    FILES.write(invalid, b'{}')
    FILES.rejects(lambda: sign(snapshot), ValueError)
    invalid.unlink()
    path = pending / '1.json'
    for body in (b'{}', b'{"update_id":2}', b'{"update_id":true}', b'{"update_id":1,"update_id":1}',
                 b'{"update_id":1,"bad":NaN}', b'\xff'):
        FILES.write(path, body)
        FILES.rejects(lambda: sign(snapshot), (ValueError, UnicodeError))
    FILES.write(path, b'{"update_id":1}')
    path.chmod(0o644)
    FILES.rejects(lambda: sign(snapshot), ValueError)
    path.chmod(0o600)
    duplicate = pending / '2.json'
    os.link(path, duplicate)
    FILES.rejects(lambda: sign(snapshot), ValueError)
    duplicate.unlink()
    path.unlink()
    path.symlink_to('/does-not-exist')
    FILES.rejects(lambda: sign(snapshot), OSError)
    path.unlink()


def test_directory_and_size(snapshot):
    done = snapshot / 'done'
    marker = done / '3'
    FILES.write(marker, b'x' * (scanner.MAX_MARKER + 1))
    FILES.rejects(lambda: sign(snapshot), ValueError)
    marker.unlink()
    extra = snapshot / 'extra'
    extra.mkdir()
    FILES.rejects(lambda: sign(snapshot), ValueError)
    extra.rmdir()
    done.chmod(0o755)
    FILES.rejects(lambda: sign(snapshot), ValueError)
    done.chmod(0o700)
    snapshot.chmod(0o777)
    FILES.rejects(lambda: sign(snapshot), ValueError)
    snapshot.chmod(0o700)
    FILES.write(snapshot / 'pending' / '1.json', b'{"update_id":1}')
    with patch.object(scanner, 'MAX_BYTES', 1):
        FILES.rejects(lambda: sign(snapshot), ValueError)


def test_scope_and_mutation(snapshot):
    original = sign(snapshot)
    for bot, operation, epoch, key in (('1234567890', FILES.OPERATION, FILES.EPOCH, FILES.KEY),
                                        (FILES.BOT, 'invalid', FILES.EPOCH, FILES.KEY),
                                        (FILES.BOT, FILES.OPERATION, True, FILES.KEY),
                                        (FILES.BOT, FILES.OPERATION, FILES.EPOCH, b'short')):
        FILES.rejects(lambda: sign_snapshot(bot, operation, epoch, key, snapshot), ValueError)
    assert sign(snapshot)['tag'] == original['tag']
    read = scanner._read
    changed = [False]
    def interrupt(directory, name, owner, device, limit):
        result = read(directory, name, owner, device, limit)
        if not changed[0] and name.endswith('.json'):
            FILES.write(snapshot / 'pending' / '2.json', json.dumps({'update_id': 2}).encode())
            changed[0] = True
        return result
    with patch.object(scanner, '_read', side_effect=interrupt):
        FILES.rejects(lambda: sign(snapshot), ValueError)


def test_go_capture_digest(root):
    snapshot = root / 'go-capture-fixture'
    snapshot.mkdir(mode=0o700)
    for directory in ('pending', 'done'):
        (snapshot / directory).mkdir(mode=0o700)
    FILES.write(snapshot / 'pending' / '42.json', b'{"update_id":42,"message":{"text":"synthetic"}}\n')
    FILES.write(snapshot / 'done' / '41', b'2026-01-01T00:00:00Z\n')
    # This digest was independently produced by the CI-built Botsaz capture.
    assert sign(snapshot)['digest'] == '97d285840ae7ee4d18ae42a1ad4b2411c4a82f536cf592d8ebfedc96875c0a98'


def run():
    if os.geteuid() != 0:
        raise RuntimeError('legacy inbox guards require a disposable root runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-legacy-guards-') as name:
        root = Path(name)
        snapshot = root / 'snapshot'
        snapshot.mkdir(mode=0o700)
        for directory in ('pending', 'done'):
            (snapshot / directory).mkdir(mode=0o700)
        test_invalid_files(snapshot)
        test_directory_and_size(snapshot)
        test_scope_and_mutation(snapshot)
        test_go_capture_digest(root)
    print('legacy inbox snapshots reject unsafe files, inconsistent input and wrong scope')


if __name__ == '__main__':
    run()
