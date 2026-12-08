#!/usr/bin/env python3
"""Exercise offline SQL journal transfers with synthetic tenant records."""
import fcntl
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import traceback

import t4panel_write_transfer as transfer
import t4panel_write_transfer_format as wire
from t4panel_write_transfer_io import Journal, PENDING
from t4panel_write_transfer_services import UNITS, require_stopped

BOT, PEER = '8863203143', '8973044179'
SOURCE, TARGET, EPOCH, OPERATION = 'source', 'target', 7, 'b' * 32
KEY = bytes(range(32))
UID = pwd.getpwnam('nobody').pw_uid


def denied(callback):
    try:
        callback()
    except (ValueError, RuntimeError, OSError):
        return
    raise AssertionError('unsafe journal transfer was accepted')


def services():
    seen = []
    def stopped(unit):
        seen.append(unit)
        return 'LoadState=loaded\nActiveState=inactive\n'
    require_stopped(stopped)
    assert tuple(seen) == UNITS
    for bad in ('LoadState=loaded\nActiveState=active\n', 'LoadState=error\nActiveState=inactive\n',
                'LoadState=not-found\nActiveState=unknown\n', 'LoadState=loaded\nActiveState=inactive\nActiveState=active\n',
                'unavailable'):
        denied(lambda: require_stopped(lambda _unit: bad))


def journal(root):
    root.mkdir(mode=0o700)
    os.chown(root, UID, -1)
    for name, content in (('.initialized', b't4panel-write-journal-v1\n'), ('.agent.lock', b'')):
        path = root / name
        path.write_bytes(content)
        path.chmod(0o600)
        os.chown(path, UID, -1)
    return root


def entry(bot, operation, status, affected):
    return {'schema': 1, 'botId': bot, 'operationId': operation, 'digest': 'a' * 64,
            'status': status, 'affectedRows': affected}


def populate(root, item):
    path = root / f"{item['botId']}.{item['operationId']}.json"
    path.write_bytes(wire.encoded(item))
    path.chmod(0o600)
    os.chown(path, UID, -1)


def export(root):
    return transfer.export_journal(root, UID, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY)


def apply(root, data, **kwargs):
    return transfer.import_journal(root, UID, data, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, **kwargs)


def validate_snapshot(source):
    with (source / '.agent.lock').open('r+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        denied(lambda: export(source))
    data = export(source)
    decoded = wire.decode(data, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY)
    assert [item['operationId'] for item in decoded['records']] == ['1' * 32, '2' * 32]
    assert PEER.encode() not in data
    changed = json.loads(data)
    changed['records'][0]['affectedRows'] = 999
    denied(lambda: apply(source, wire.encoded(changed)))
    denied(lambda: wire.decode(data, PEER, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    denied(lambda: wire.decode(data, BOT, TARGET, SOURCE, EPOCH, OPERATION, KEY))
    denied(lambda: wire.decode(data, BOT, SOURCE, TARGET, EPOCH + 1, OPERATION, KEY))
    denied(lambda: wire.decode(data, BOT, SOURCE, TARGET, EPOCH, 'c' * 32, KEY))
    denied(lambda: wire.decode(data, BOT, SOURCE, TARGET, EPOCH, OPERATION, b'wrong' * 8))
    denied(lambda: wire.decode(data + b' ' * wire.MAX_BYTES, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    duplicate = data.replace(b'{"botId":', b'{"botId":"duplicate","botId":', 1)
    denied(lambda: wire.decode(duplicate, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    one = entry(BOT, '1' * 32, 'completed', 1)
    denied(lambda: wire.build(BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, [one, one]))
    denied(lambda: wire.build(BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY,
                              [entry(BOT, f'{index:032x}', 'completed', 1) for index in range(513)]))
    denied(lambda: wire.build(BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY,
                              [entry(BOT, '1' * 32, 'completed', True)]))
    return data


def interruption(root, data, stage):
    def fail(current):
        if current == stage:
            raise RuntimeError('injected interruption')
    denied(lambda: apply(root, data, fault=fail))
    if stage not in ('marker_staged', 'marker_removed'):
        assert (root / PENDING).exists()
    try:
        result = apply(root, data)
    except Exception as error:
        raise AssertionError(f'could not recover after {stage}') from error
    assert result['records'] == 2 and result['safeToActivate'] is False
    assert not (root / PENDING).exists()
    with Journal(root, UID) as target:
        assert len(target.records(BOT)) == 2
        assert target.records(PEER) == []
    again = apply(root, data)
    assert again['imported'] == 0


def conflicts(root, data):
    populate(root, entry(BOT, '1' * 32, 'completed', 99))
    denied(lambda: apply(root, data))
    assert not (root / PENDING).exists()
    assert json.loads((root / f"{BOT}.{'1' * 32}.json").read_bytes())['affectedRows'] == 99


def different_pending(root, data):
    def interrupt(stage):
        if stage == 'marker_sealed':
            raise RuntimeError('interrupted')
    denied(lambda: apply(root, data, fault=interrupt))
    original = json.loads(data)
    original['records'][0]['digest'] = 'f' * 64
    changed = wire.build(BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, original['records'])
    denied(lambda: apply(root, wire.encoded(changed)))
    assert (root / PENDING).exists()
    assert apply(root, data)['records'] == 2


def unsafe_files(root):
    (root / '.agent.lock').unlink()
    (root / '.agent.lock').symlink_to('/etc/passwd')
    denied(lambda: export(root))
    (root / '.agent.lock').unlink()
    path = root / '.agent.lock'
    path.touch(mode=0o600)
    os.chown(path, UID, -1)
    record_path = root / f"{BOT}.{'1' * 32}.json"
    record_path.symlink_to('/etc/passwd')
    denied(lambda: export(root))
    record_path.unlink()
    populate(root, entry(BOT, '1' * 32, 'completed', 1))
    os.link(record_path, root / '.extra-link')
    denied(lambda: export(root))


def peer_temporary(root, data):
    def interrupt(stage):
        if stage == 'marker_sealed':
            raise RuntimeError('interrupted')
    denied(lambda: apply(root, data, fault=interrupt))
    peer_temp = root / f".import-{PEER}-{OPERATION}-{'f' * 32}.tmp"
    peer_temp.write_bytes(b'peer fixture')
    peer_temp.chmod(0o600)
    os.chown(peer_temp, UID, -1)
    denied(lambda: apply(root, data))
    assert peer_temp.exists() and (root / PENDING).exists()
    peer_temp.unlink()
    assert apply(root, data)['records'] == 2


def command_line(root, source):
    bundle = root / 'bundle'
    bundle.mkdir(mode=0o700)
    keyfile, snapshot = bundle / 'key', bundle / 'snapshot.json'
    keyfile.write_bytes(KEY)
    keyfile.chmod(0o600)
    target = journal(root / 'cli-target')
    command = [sys.executable, str(Path(__file__).with_name('write-journal-transfer.py'))]
    options = ['--bot-id', BOT, '--source', SOURCE, '--target', TARGET, '--epoch', str(EPOCH),
               '--operation', OPERATION, '--key-file', str(keyfile), '--snapshot', str(snapshot),
               '--agent-user', 'nobody']
    result = subprocess.run(command + ['export', '--journal', str(source), *options],
                            capture_output=True, text=True, timeout=15, check=True)
    assert json.loads(result.stdout)['safeToActivate'] is False
    original = snapshot.read_bytes()
    result = subprocess.run(command + ['export', '--journal', str(source), *options],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode != 0 and snapshot.read_bytes() == original
    result = subprocess.run(command + ['import', '--journal', str(target), *options],
                            capture_output=True, text=True, timeout=15, check=True)
    assert json.loads(result.stdout)['records'] == 2
    denied_options = options.copy()
    denied_options[1] = '7654321098'
    result = subprocess.run(command + ['import', '--journal', str(target), *denied_options],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode != 0


def main():
    if os.geteuid() != 0 or os.environ.get('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root GitHub Actions runner')
    with tempfile.TemporaryDirectory(prefix='t4-write-transfer-') as name:
        services()
        root = Path(name)
        source = journal(root / 'source')
        populate(source, entry(BOT, '1' * 32, 'completed', 1))
        populate(source, entry(BOT, '2' * 32, 'indeterminate', None))
        populate(source, entry(PEER, '3' * 32, 'completed', 1))
        data = validate_snapshot(source)
        for index, stage in enumerate(('marker_staged', 'marker_linked', 'marker_sealed', 'record_staged',
                                       'record_linked', 'record_sealed', 'before_complete', 'marker_removed')):
            interruption(journal(root / f'target-{index}'), data, stage)
        conflicts(journal(root / 'conflict'), data)
        different_pending(journal(root / 'different-pending'), data)
        unsafe_files(journal(root / 'unsafe'))
        peer_temporary(journal(root / 'peer-temporary'), data)
        command_line(root, source)
    print('offline journal transfer: identity, authentication, interruption and peer isolation passed')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(f'write journal transfer fixture failed: {error}', file=sys.stderr)
        traceback.print_exc()
        raise SystemExit(1)
