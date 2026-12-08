#!/usr/bin/env python3
"""Exercise authenticated offline recovery-set transfer on an isolated CI runner."""
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from unittest.mock import patch

import t4panel_backup_transfer as backup
import t4panel_recovery_pair as pair
import t4panel_recovery_pair_tls as transport
import t4panel_write_transfer as writes
import t4panel_write_transfer_format as wire


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


BACKUP = module('backup_fixture', 'test-backup-transfer.py')
WRITES = module('write_fixture', 'test-write-journal-transfer.py')
BOT, PEER = BACKUP.BOT, WRITES.PEER
SOURCE, TARGET, EPOCH, OPERATION, KEY = BACKUP.SOURCE, BACKUP.TARGET, BACKUP.EPOCH, BACKUP.OPERATION, BACKUP.KEY


def snapshot(root):
    source = WRITES.journal(root / 'source-journal')
    WRITES.populate(source, WRITES.entry(BOT, '1' * 32, 'completed', 7))
    WRITES.populate(source, WRITES.entry(BOT, '2' * 32, 'indeterminate', None))
    WRITES.populate(source, WRITES.entry(PEER, '3' * 32, 'completed', 9))
    return writes.export_journal(source, WRITES.UID, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY)


def exchange(server, client, pins, destination, bundle, data, *, key=KEY, epoch=EPOCH, peer=None):
    return BACKUP.TLS.exchange(server, client,
        lambda secure: transport.send_pair(secure, bundle, data, BOT, SOURCE, TARGET, epoch, OPERATION, key,
                                           peer or pins[0], timeout=10),
        lambda secure: transport.receive_pair(secure, destination, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY,
                                              pins[1], timeout=10))


def stored(result):
    sent, received = result
    if isinstance(sent, Exception) or isinstance(received, Exception):
        raise AssertionError(f'recovery set transfer failed: {sent!r}; {received!r}')
    assert sent['stored'] and received['stored'] and not sent['safeToActivate'] and not received['safeToActivate']
    return Path(received['path'])


def interrupted(server, client, pins, destination, bundle, data):
    def sender(secure):
        backup.send_backup(secure, bundle, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, pins[0], timeout=10)
        secure.sendall(struct.pack('!I', 100) + b'partial')
    sent, received = BACKUP.TLS.exchange(server, client, sender,
        lambda secure: transport.receive_pair(secure, destination, BOT, SOURCE, TARGET, EPOCH, OPERATION,
                                              KEY, pins[1], timeout=10))
    assert not isinstance(sent, Exception) and isinstance(received, Exception)
    assert (destination / f'backup-bundle-{BOT}-{OPERATION}').is_dir()
    assert not (destination / f'recovery-pair-{BOT}-{OPERATION}').exists()
    stored(exchange(server, client, pins, destination, bundle, data))


def lost_receipt(server, client, pins, destination, bundle, data):
    original = transport.send
    def drop(sock, content, until):
        if content == b'\x02':
            raise OSError('synthetic lost receipt')
        return original(sock, content, until)
    with patch.object(transport, 'send', side_effect=drop):
        sent, received = exchange(server, client, pins, destination, bundle, data)
    assert isinstance(sent, Exception) and isinstance(received, OSError)
    transport.verify_stored(destination, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY)
    stored(exchange(server, client, pins, destination, bundle, data))


def reject_mismatch(root, destination, bundle, data):
    received = destination / f'backup-bundle-{BOT}-{OPERATION}'
    receipt, original = transport.read_pair(destination / f'recovery-pair-{BOT}-{OPERATION}')
    assert original == data and PEER.encode() not in data
    for candidate in (data + b' ', wire.encoded(wire.build(BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, []))):
        WRITES.denied(lambda: pair.validate(received, candidate, receipt, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    changed = json.loads(receipt)
    changed['backupTag'] = '0' * 64
    WRITES.denied(lambda: pair.validate(received, data, wire.encoded(changed), BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    WRITES.denied(lambda: pair.validate(received, data, receipt, PEER, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    WRITES.denied(lambda: pair.validate(received, data, receipt, BOT, TARGET, SOURCE, EPOCH, OPERATION, KEY))
    WRITES.denied(lambda: pair.validate(received, data, receipt, BOT, SOURCE, TARGET, EPOCH + 1, OPERATION, KEY))
    WRITES.denied(lambda: pair.validate(received, data, receipt, BOT, SOURCE, TARGET, EPOCH, OPERATION, b'x' * 32))
    duplicate = receipt.replace(b'{', b'{"schema":1,', 1)
    WRITES.denied(lambda: pair.validate(received, data, duplicate, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    other = BACKUP.fixture(root, 'other')
    other_receipt = pair.make(other, data, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY)
    WRITES.denied(lambda: pair.validate(received, data, other_receipt, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    assert pair.make(bundle, data, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY) == receipt


def imported(root, destination):
    verified, data = transport.verify_stored(destination, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY)
    assert verified['verified'] and not verified['safeToActivate']
    target = WRITES.journal(root / 'target-journal')
    WRITES.populate(target, WRITES.entry(PEER, 'f' * 32, 'completed', 3))
    result = writes.import_journal(target, WRITES.UID, data, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY)
    assert result['imported'] == 2 and not result['safeToActivate']
    with WRITES.Journal(target, WRITES.UID) as journal:
        assert [(item['status'], item['affectedRows']) for item in journal.records(BOT)] == [
            ('completed', 7), ('indeterminate', None)]
        assert journal.records(PEER)[0]['affectedRows'] == 3


def command_line(root, destination):
    key_path = root / 'pair.key'
    key_path.write_bytes(KEY)
    key_path.chmod(0o600)
    target = WRITES.journal(root / 'cli-journal')
    command = [sys.executable, str(Path(pair.__file__).with_name('transfer-recovery-pair.py'))]
    common = ['--bot-id', BOT, '--source', SOURCE, '--target', TARGET, '--epoch', str(EPOCH),
              '--operation', OPERATION, '--key-file', str(key_path), '--destination-dir', str(destination)]
    result = subprocess.run(command + ['verify', *common], capture_output=True, text=True, timeout=15, check=True)
    assert json.loads(result.stdout)['verified'] is True
    result = subprocess.run(command + ['import', *common, '--journal', str(target), '--agent-user', 'nobody'],
                            capture_output=True, text=True, timeout=15, check=True)
    assert json.loads(result.stdout)['imported'] == 2
    denied = common.copy()
    denied[1] = '7654321098'
    result = subprocess.run(command + ['verify', *denied], capture_output=True, text=True, timeout=15)
    assert result.returncode != 0


def abrupt_publication(root, bundle, data):
    receipt = pair.make(bundle, data, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY)
    inputs = root / 'crash-inputs'
    inputs.mkdir(mode=0o700)
    receipt_path, snapshot_path = inputs / 'pair.json', inputs / 'journal.json'
    receipt_path.write_bytes(receipt)
    snapshot_path.write_bytes(data)
    final_name = f'recovery-pair-{BOT}-{OPERATION}'
    helper = Path(__file__).with_name('test-recovery-pair-crash.py')
    for index, stage in enumerate(('stage_created', 'tree_created', 'receipt_written', 'journal_written',
                                   'before_publish', 'after_publish')):
        destination = root / f'crash-{index}'
        destination.mkdir(mode=0o700)
        peer = destination / f'.incoming-recovery-pair-{PEER}-{OPERATION}-{("f" * 32)}'
        peer.mkdir(mode=0o700)
        result = subprocess.run([sys.executable, str(helper), str(destination), final_name, str(receipt_path),
                                 str(snapshot_path), stage], timeout=15, check=False)
        assert result.returncode == 73
        final = destination / final_name
        transport.clean_stages(destination, final)
        transport.publish(destination, final, receipt, data)
        assert transport.read_pair(final) == (receipt, data) and peer.is_dir()
        assert not any(path.name.startswith('.incoming-' + final_name) for path in destination.iterdir())
    destination = root / 'unsafe-stage'
    destination.mkdir(mode=0o700)
    final = destination / final_name
    stage = destination / f'.incoming-{final_name}-{("0" * 32)}'
    stage.symlink_to('/tmp')
    WRITES.denied(lambda: transport.clean_stages(destination, final))
    assert stage.is_symlink()


def run():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-recovery-pair-') as name:
        root = Path(name)
        bundle, data = BACKUP.fixture(root), snapshot(root)
        certs, destination, partial, lost = (root / part for part in ('certs', 'destination', 'partial', 'lost'))
        for directory in (certs, destination, partial, lost):
            directory.mkdir(mode=0o700)
        server, client, pins = BACKUP.TLS.certificates(certs)
        final = stored(exchange(server, client, pins, destination, bundle, data))
        assert stored(exchange(server, client, pins, destination, bundle, data)) == final
        reject_mismatch(root, destination, bundle, data)
        different = wire.encoded(wire.build(BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, []))
        sent, received = exchange(server, client, pins, destination, bundle, different)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
        for kwargs in ({'key': b'x' * 32}, {'epoch': EPOCH + 1}, {'peer': '0' * 64}):
            sent, received = exchange(server, client, pins, partial, bundle, data, **kwargs)
            assert isinstance(sent, Exception) and isinstance(received, Exception)
        interrupted(server, client, pins, partial, bundle, data)
        lost_receipt(server, client, pins, lost, bundle, data)
        imported(root, destination)
        command_line(root, destination)
        abrupt_publication(root, bundle, data)
        stored_journal = final / 'journal.json'
        content = stored_journal.read_bytes()
        stored_journal.write_bytes(content + b' ')
        WRITES.denied(lambda: transport.verify_stored(destination, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY))
        stored_journal.write_bytes(content)
        stored_journal.unlink()
        stored_journal.symlink_to('/etc/passwd')
        WRITES.denied(lambda: transport.verify_stored(destination, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY))
        assert not any(path.name.startswith('.incoming-recovery-') for path in destination.iterdir())
    print('recovery set: authenticated pairing, interrupted transfer, replay and peer isolation passed')


if __name__ == '__main__':
    run()
