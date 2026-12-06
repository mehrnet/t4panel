#!/usr/bin/env python3
"""Rehearse state and legacy inbox transfer into one fenced synthetic target."""
import importlib.util
import json
import os
from pathlib import Path
import pwd
import tempfile
from http.server import ThreadingHTTPServer
from threading import Thread

from t4panel_legacy_inbox_auth import sign_snapshot
from t4panel_legacy_inbox_capture import _capture_mac, sign_captured
from t4panel_legacy_inbox_import import import_fenced
from t4panel_telegram_close import close_fenced
from t4panel_telegram_closed_capture import capture_closed
from t4panel_telegram_fenced_install import install_fenced
from t4panel_update_store import InboxError

SPEC = importlib.util.spec_from_file_location('install_fixture', Path(__file__).with_name('test-telegram-state-install-e2e.py'))
INSTALL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(INSTALL)
BOT, OPERATION, KEY = INSTALL.BOT, INSTALL.OPERATION, INSTALL.KEY


def snapshot(root):
    root.mkdir(mode=0o700)
    wrapper = root / f'legacy-inbox-{BOT}-{OPERATION}'
    wrapper.mkdir(mode=0o700)
    root = wrapper / 'snapshot'
    root.mkdir(mode=0o700)
    for name in ('pending', 'done'):
        (root / name).mkdir(mode=0o700)
    for path, content in ((root / 'pending' / '1.json', b'{"update_id":1}\n'),
                          (root / 'done' / '2', b'2026-01-01T00:00:00Z\n')):
        path.write_bytes(content)
        path.chmod(0o600)
    summary = sign_snapshot(BOT, OPERATION, 2, KEY, root)
    receipt = {'botId': BOT, 'operationId': OPERATION, 'epoch': 2, 'generation': 'b' * 32,
               'snapshot': wrapper.name + '/snapshot', 'digest': summary['digest'],
               'pending': 1, 'done': 1, 'bytes': sum(path.stat().st_size for path in
                   (root / 'pending' / '1.json', root / 'done' / '2')),
               'sourceComplete': False, 'executionDrained': 'unknown'}
    receipt['captureTag'] = _capture_mac(receipt, KEY)
    (wrapper / 'capture.json').write_text(json.dumps(receipt))
    (wrapper / 'capture.json').chmod(0o600)
    return wrapper, root


def exercise(root, server, service, token):
    manager, source_store, settings = INSTALL.CLOSE.fixture(root / 'source-control', server)
    target_store = None
    try:
        source, archives, incoming, staging, journals, target, certs, legacy = (root / part for part in
            ('source-state', 'archives', 'incoming', 'staging', 'journals', 'target-state', 'certs', 'legacy'))
        INSTALL.source_tree(source, service, token)
        for private in (archives, incoming, staging, journals, certs):
            private.mkdir(mode=0o700)
        target.mkdir(mode=0o750)
        os.chown(target, service.pw_uid, service.pw_gid)
        wrapper, copied = snapshot(legacy)
        assert close_fenced(source_store, manager, OPERATION, 2, config_root=settings)['phase'] == 'closed'
        receipt = capture_closed(source_store, manager, OPERATION, 2, KEY, source, archives,
                                 service_uid=service.pw_uid, service_gid=service.pw_gid, config_root=settings)
        archive = archives / f'telegram-state-{BOT}-{OPERATION}.tar.gz'
        INSTALL.transfer(archive, incoming, certs, token, receipt['tag'])
        target_manager, target_store = INSTALL.target_fixture(root)
        installed = install_fenced(target_store, target_manager, token, OPERATION, 2, KEY, receipt['tag'],
                                   incoming / archive.name, staging, journals, target,
                                   service_uid=service.pw_uid, service_gid=service.pw_gid)
        assert installed['installed']
        legacy_tag = sign_captured(BOT, OPERATION, 2, 'b' * 32, KEY, wrapper)['tag']
        imported = import_fenced(target_store, target_manager, OPERATION, 2, KEY, legacy_tag, copied)
        assert imported['pending'] == 1 and imported['unverifiedDone'] == 1 and not imported['safeToActivate']
        assert [row['updateId'] for row in target_store.uncertain()] == [1]
        INSTALL.CLOSE.rejects(lambda: target_store.enqueue({'update_id': 2}), InboxError)
        assert import_fenced(target_store, target_manager, OPERATION, 2, KEY, legacy_tag, copied)['alreadyApplied']
        assert (target / token / 'td.binlog').read_bytes() == b'synthetic closed and transferred state'
        INSTALL.CLOSE.rejects(lambda: manager.start(BOT, timeout=0), RuntimeError)
        INSTALL.CLOSE.rejects(lambda: target_manager.start(BOT, timeout=0), RuntimeError)
        assert server.calls.count('close') == 1
    finally:
        source_store.close()
        if target_store is not None:
            target_store.close()


def run():
    if os.geteuid() != 0:
        raise RuntimeError('legacy inbox integration requires a disposable root runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-legacy-e2e-') as name:
        root = Path(name)
        root.chmod(0o755)
        server = ThreadingHTTPServer(('127.0.0.1', 0), INSTALL.CLOSE.Handler)
        server.calls, server.behaviors = [], ['success']
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            exercise(root, server, pwd.getpwnam('nobody'), BOT + ':' + 'A' * 24)
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
    print('synthetic closed state and legacy inbox reach the same fenced target')


if __name__ == '__main__':
    run()
