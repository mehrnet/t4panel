#!/usr/bin/env python3
"""Capture and transfer synthetic closed recovery data from a disposable zone."""
import importlib.util
import json
import os
from contextlib import ExitStack
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, '/t4/scripts')
from t4panel_legacy_transfer_credentials import tls_context
from t4panel_recovery_closed_verify import receipt as closed_receipt, verify
from t4panel_recovery_inbox import receipt as inbox_receipt
from t4panel_telegram_state_snapshot import capture as capture_telegram
from t4panel_update_intake import set_paused
from t4panel_update_snapshot import export, _write
import test_recovery_handoff_runtime as runtime
from t4panel_update_store import UpdateStore
import t4panel_session_transfer_format as sessions


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, '/t4/scripts/' + filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


BASE = module('paired_source', 'test-recovery-zone-source.py')
DB, PAIR = BASE.DB, BASE.PAIR
TOKEN = PAIR.BOT + ':' + 'A' * 24
COMMON = (PAIR.BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)


def settings(root):
    config = root / 'settings'
    config.mkdir(mode=0o700)
    path = config / (PAIR.BOT + '.json')
    path.write_text(json.dumps({'schema': 1, 'botId': PAIR.BOT, 'token': TOKEN,
        'target': 'http://127.0.0.1:8080/bot', 'apiHost': '127.0.0.1', 'apiPort': 48081}))
    path.chmod(0o600)
    return config


def inbox(root, destination, manager):
    active = root / 'inbox'
    active.mkdir(mode=0o700)
    UpdateStore.provision(PAIR.BOT, active)
    store = UpdateStore(PAIR.BOT, active)
    try:
        assert store.enqueue({'update_id': 5})
        lease, rows = store.claim(limit=1)
        assert rows[0][0] == 5 and store.mark_started(lease, 5) and store.ack(lease, [5]) == 1
        assert store.enqueue({'update_id': 10}) and store.enqueue({'update_id': 11})
        lease, rows = store.claim(limit=1)
        assert rows[0][0] == 10 and store.mark_started(lease, 10) and store.mark_uncertain(lease, 10)
        set_paused(PAIR.BOT, active, True)
        Path(export(store, manager, destination.parent)['path']).rename(destination)
    finally:
        store.close()


def assemble(root, pair, manager):
    closed = root / 'closed-set'
    closed.mkdir(mode=0o700)
    source, telegram, state = closed / 'source', closed / 'telegram', root / 'telegram-state'
    for path in (source, telegram, state):
        path.mkdir(mode=0o700)
    shutil.copytree(pair, source / 'recovery')
    inbox(root, source / 'inbox', manager)
    _write(source / 'set.json', inbox_receipt(source, *COMMON))
    tree = state / TOKEN
    tree.mkdir(mode=0o700)
    (tree / 'td.binlog').write_bytes(b'synthetic closed Telegram state')
    (tree / 'td.binlog').chmod(0o600)
    snapshot = capture_telegram(PAIR.BOT, TOKEN, PAIR.OPERATION, PAIR.KEY, state, telegram,
                                service_uid=os.geteuid(), service_gid=os.getegid())
    _write(closed / 'session.json', sessions.encoded(sessions.build(*COMMON, 123, 456)))
    _write(closed / 'closed.json', closed_receipt(closed, *COMMON, snapshot['tag']))
    assert verify(closed, *COMMON, TOKEN)['sessionStateIncluded']
    return closed


def interrupt(closed, address, credentials):
    context = tls_context(credentials / 'ca.pem', credentials / 'client.pem', credentials / 'client.key', server=False)
    saved = (closed / 'closed.json').read_bytes()
    with socket.create_connection((address, 45679), timeout=10) as connection:
        with context.wrap_socket(connection, server_hostname='zone.test') as secure:
            secure.sendall(struct.pack('!I', len(saved)) + saved)
            assert secure.recv(1) == b'\x01'
            secure.sendall(struct.pack('!Q', 300) + b'partial')


def send(closed, config, address, pin, common=COMMON, credentials=Path('/credentials')):
    bot, source, target, epoch, operation, _ = common
    # Docker names the reverse peer; the transfer CLI accepts a literal IP.
    address = socket.gethostbyname(address)
    args = [sys.executable, '/t4/scripts/transfer-recovery-pair.py', 'send-closed-complete',
            '--bot-id', bot, '--source', source, '--target', target,
            '--operation', operation, '--epoch', str(epoch), '--key-file', '/credentials/backup.key',
            '--ca', str(credentials / 'ca.pem'), '--certificate', str(credentials / 'client.pem'),
            '--private-key', str(credentials / 'client.key'), '--peer-sha256', pin, '--address', address,
            '--port', '45679', '--timeout', '90', '--server-name', 'zone.test',
            '--capture-dir', str(closed), '--webhook-config-dir', str(config)]
    interrupt(closed, address, credentials)
    for _ in range(30):
        result = subprocess.run(args, text=True, capture_output=True, timeout=100)
        if result.returncode == 0:
            break
        time.sleep(0.25)
    else:
        raise RuntimeError('closed recovery transfer did not recover after interruption')
    assert json.loads(result.stdout)['stored'] and TOKEN not in result.stdout + result.stderr


def main():
    if len(sys.argv) != 4 or os.geteuid() != 0:
        raise RuntimeError('requires an isolated root source zone, address and pin')
    private = Path('/tmp/zone-private')
    private.mkdir(mode=0o700)
    (private / 'source-only').write_text('source')
    with tempfile.TemporaryDirectory(prefix='source-', dir=private) as name:
        root = Path(name)
        server, socket_path = DB.start_server(root, 'source')
        try:
            with ExitStack() as stack:
                def stage_tree(tree, client):
                    nonlocal manager
                    shutil.copyfile(Path(__file__).with_name('test-recovery-handoff.php'), tree / 'runtime.php')
                    manager = stack.enter_context(runtime.runtime(root, socket_path, tree, client))
                    manager.start(PAIR.BOT, 2)
                    assert runtime.post(PAIR.BOT, runtime.TREE.parent, runtime.SOCKETS,
                                        'runtime.php', {'update_id': 0}, timeout=5) == 200
                    manager.stop(PAIR.BOT, 2)
                    runtime.stopped(manager)
                    return runtime.TREE

                manager = None
                seed = root / 'initial'
                seed.mkdir(mode=0o700)
                client, pair = BASE.prepare(seed, socket_path, stage_tree=stage_tree)
                config = settings(root)
                send(assemble(seed, pair, manager), config, sys.argv[1], sys.argv[2])
                assert runtime.events(client) == []
                reverse = module('reverse_fixture', 'test-recovery-handoff-return.py')
                reverse.resume(root, config, sys.argv[3], manager, client)
        finally:
            DB.stop_server(server)
    assert not (private / 'target-only').exists()
    print('T4_CLOSED_SOURCE_VERIFIED', flush=True)


if __name__ == '__main__':
    main()
