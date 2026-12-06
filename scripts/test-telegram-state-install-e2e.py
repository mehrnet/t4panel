#!/usr/bin/env python3
"""Rehearse synthetic closure, authenticated transfer and fenced target publication."""
import importlib.util
import os
from pathlib import Path
import pwd
import tempfile
from http.server import ThreadingHTTPServer
from threading import Thread

from t4panel_migration_fence import protect
from t4panel_telegram_close import close_fenced
from t4panel_telegram_closed_capture import capture_closed
from t4panel_telegram_fenced_install import install_fenced
from t4panel_telegram_state_tls import receive_state, send_state
from t4panel_update_intake import set_paused
from t4panel_update_store import UpdateStore
import t4panel_telegram_install_journal as journal

BOT = '8863203143'
OPERATION, KEY = 'a' * 32, b'k' * 32


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CLOSE = load('close_fixture', 'test-telegram-close.py')
LIFECYCLE = load('target_lifecycle', 'test-t4panel-lifecycle.py')
TLS = load('install_tls', 'test-tls-fixture.py')


def source_tree(root, service, token):
    root.mkdir(mode=0o750)
    os.chown(root, service.pw_uid, service.pw_gid)
    tree = root / token
    tree.mkdir(mode=0o700)
    os.chown(tree, service.pw_uid, service.pw_gid)
    data = tree / 'td.binlog'
    data.write_bytes(b'synthetic closed and transferred state')
    data.chmod(0o600)
    os.chown(data, service.pw_uid, service.pw_gid)


def target_fixture(root):
    control, inbox = root / 'target-control', root / 'target-inbox'
    control.mkdir(mode=0o700)
    inbox.mkdir(mode=0o700)
    manager, _routes, _runtime, _locks = LIFECYCLE.fixture(control)
    UpdateStore.provision(BOT, inbox, owner=0)
    store = UpdateStore(BOT, inbox, owner=0)
    manager.stop(BOT, timeout=0)
    set_paused(BOT, inbox, True, owner=0)
    protect(manager, BOT, 2, OPERATION)
    return manager, store


def transfer(source, destination, certificates, token, tag):
    server, client, pins = TLS.certificates(certificates)
    sent, received = TLS.exchange(server, client,
        lambda secure: send_state(secure, source, BOT, token, OPERATION, KEY, tag, pins[0], owner=0, timeout=10),
        lambda secure: receive_state(secure, destination, BOT, token, OPERATION, KEY, pins[1], owner=0, timeout=10))
    if isinstance(sent, Exception) or isinstance(received, Exception):
        raise RuntimeError('synthetic encrypted Telegram state transfer failed')
    assert sent['stored'] and received['stored']


def run():
    if os.geteuid() != 0:
        raise RuntimeError('end-to-end installation fixture requires a disposable root runner')
    service = pwd.getpwnam('nobody')
    token = BOT + ':' + 'A' * 24
    with tempfile.TemporaryDirectory(prefix='t4panel-install-e2e-') as name:
        root = Path(name)
        root.chmod(0o755)
        server = ThreadingHTTPServer(('127.0.0.1', 0), CLOSE.Handler)
        server.calls, server.behaviors = [], ['success']
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        source_store = target_store = None
        try:
            manager, source_store, settings = CLOSE.fixture(root / 'source-control', server)
            source, archives, incoming, staging, journals, target, certs = (root / part for part in
                ('source-state', 'archives', 'incoming', 'staging', 'journals', 'target-state', 'certs'))
            source_tree(source, service, token)
            for private in (archives, incoming, staging, journals, certs):
                private.mkdir(mode=0o700)
            target.mkdir(mode=0o750)
            os.chown(target, service.pw_uid, service.pw_gid)
            capture = lambda: capture_closed(source_store, manager, OPERATION, 2, KEY, source, archives,
                service_uid=service.pw_uid, service_gid=service.pw_gid, config_root=settings)
            CLOSE.rejects(capture, RuntimeError)
            assert close_fenced(source_store, manager, OPERATION, 2, config_root=settings)['phase'] == 'closed'
            receipt = capture()
            archive = archives / f'telegram-state-{BOT}-{OPERATION}.tar.gz'
            transfer(archive, incoming, certs, token, receipt['tag'])
            target_manager, target_store = target_fixture(root)
            result = install_fenced(target_store, target_manager, token, OPERATION, 2, KEY, receipt['tag'],
                incoming / archive.name, staging, journals, target,
                service_uid=service.pw_uid, service_gid=service.pw_gid)
            assert result['installed'] and journal.read(journals, BOT, 0)['phase'] == 'installed'
            assert (target / token / 'td.binlog').read_bytes() == b'synthetic closed and transferred state'
            CLOSE.rejects(lambda: manager.start(BOT, timeout=0), RuntimeError)
            CLOSE.rejects(lambda: target_manager.start(BOT, timeout=0), RuntimeError)
            assert server.calls.count('close') == 1
        finally:
            if source_store is not None:
                source_store.close()
            if target_store is not None:
                target_store.close()
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
    print('synthetic closure, encrypted state transfer and fenced target installation passed')


if __name__ == '__main__':
    run()
