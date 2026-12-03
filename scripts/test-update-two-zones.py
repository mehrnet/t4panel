#!/usr/bin/env python3
"""Rehearse a fenced inbox handoff between two disposable local zones."""
from http.client import HTTPConnection
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from threading import Thread
from unittest.mock import patch

from t4panel_update_intake import set_paused
from t4panel_update_compare import fingerprint, preserves
from t4panel_update_lifecycle import dispatch_guarded
from t4panel_update_server import Server
from t4panel_update_snapshot import export
from t4panel_update_snapshot_auth import signature
from t4panel_update_rollback import rollback_local
from t4panel_update_rollback_reconcile import reconcile_rollback
from t4panel_update_snapshot import _write as snapshot_write
from t4panel_update_snapshot import _sync as snapshot_sync
from t4panel_update_store import UpdateStore
from t4panel_update_transfer_ledger import restore_once

BOT, PEER = '8863203143', '8973044179'
SECRET = 'local-receiver-secret'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def post(server, update):
    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
    try:
        connection.request('POST', '/' + BOT, json.dumps(update).encode(),
                           {'X-Telegram-Bot-Api-Secret-Token': SECRET})
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def zone(root):
    root.mkdir(mode=0o700)
    manager, readiness, _runtime, _locks = FIXTURE.fixture(root)
    inbox, settings = root / 'inbox', root / 'settings'
    inbox.mkdir(mode=0o700)
    settings.mkdir(mode=0o700)
    server = Server(('127.0.0.1', 0), settings, inbox, owner=os.geteuid(), bots={BOT})
    config = {'schema': 1, 'botId': BOT, 'token': BOT + ':' + 'A' * 24,
              'target': f'http://127.0.0.1:{server.server_port}/{BOT}',
              'apiHost': '127.0.0.1', 'apiPort': 48081, 'secretToken': SECRET}
    path = settings / (BOT + '.json')
    path.write_text(json.dumps(config))
    path.chmod(0o600)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    return manager, readiness, inbox, server, worker


def run(*, fail_after_replace=False):
    with tempfile.TemporaryDirectory(prefix='t4panel-two-zones-') as name:
        root = Path(name)
        source = zone(root / 'source')
        target = zone(root / 'target')
        src_manager, src_routes, src_inbox, src_server, _src_thread = source
        dst_manager, dst_routes, dst_inbox, dst_server, _dst_thread = target
        snapshots, received, ledger = root / 'snapshots', root / 'received', root / 'ledger'
        for directory in (snapshots, received, ledger):
            directory.mkdir(mode=0o700)
        try:
            UpdateStore.provision(BOT, src_inbox, owner=os.geteuid())
            UpdateStore.provision(PEER, src_inbox, owner=os.geteuid())
            peer = UpdateStore(PEER, src_inbox, owner=os.geteuid())
            peer.enqueue({'update_id': 7})
            src_manager.start(BOT, timeout=0)
            update = {'update_id': 42, 'message': {'text': 'synthetic'}}
            assert post(src_server, update) == 200
            assert src_manager.stop(BOT, timeout=0)['state'] == 'stopped'
            assert set_paused(BOT, src_inbox, True, owner=os.geteuid())
            assert post(src_server, {'update_id': 43}) == 503
            dst_manager.stop(BOT, timeout=0)
            set_paused(BOT, dst_inbox, True, owner=os.geteuid())
            source_store = UpdateStore(BOT, src_inbox, owner=os.geteuid())
            origin_db = None
            try:
                snapshot = Path(export(source_store, src_manager, snapshots)['path'])
                origin_db = sqlite3.connect((snapshot / f'updates-{BOT}.sqlite3').as_uri() + '?mode=ro&immutable=1', uri=True)
                assert fingerprint(source_store.db) == fingerprint(origin_db)
                target_snapshot = received / 'snapshot'
                shutil.copytree(snapshot, target_snapshot)
                key, transfer = b't' * 32, 'f' * 32
                tag = signature(BOT, snapshot, transfer, key, owner=os.geteuid())
                manifest = target_snapshot / 'manifest.json'
                original = manifest.read_bytes()
                manifest.write_text('{}')
                try:
                    restore_once(BOT, target_snapshot, dst_inbox, dst_manager, transfer, key, tag, ledger)
                except ValueError:
                    pass
                else:
                    raise AssertionError('tampered snapshot was accepted')
                manifest.write_bytes(original)
                assert restore_once(BOT, target_snapshot, dst_inbox, dst_manager, transfer, key, tag, ledger)['restored']
                assert post(dst_server, update) == 503
                set_paused(BOT, dst_inbox, False, owner=os.geteuid())
                dst_manager.start(BOT, timeout=0)
                assert post(dst_server, update) == 200
                target_store = UpdateStore(BOT, dst_inbox, owner=os.geteuid())
                try:
                    seen = []
                    def deliver(bot, _trees, _sockets, _script, payload, **_kwargs):
                        seen.append((bot, payload['update_id']))
                        return 200
                    assert dispatch_guarded(target_store, dst_manager, tree_root='/unused', socket_root='/unused',
                        script='bot.php', host='bot.example', secret_token=SECRET, deliver=deliver)['state'] == 'succeeded'
                    assert post(dst_server, update) == 200 and target_store.stats()['total'] == 0
                    assert seen == [(BOT, 42)]
                    assert preserves(origin_db, target_store.db)
                    target_store.db.execute('BEGIN IMMEDIATE')
                    try:
                        target_store.db.execute('DELETE FROM receipts WHERE update_id=42')
                        assert not preserves(origin_db, target_store.db)
                    finally:
                        target_store.db.execute('ROLLBACK')
                    assert source_store.stats()['total'] == 1 and peer.stats()['total'] == 1
                    assert src_routes.enabled(PEER) and dst_routes.enabled(PEER)
                    assert post(src_server, update) == 503
                    assert dst_manager.stop(BOT, timeout=0)['state'] == 'stopped'
                    assert set_paused(BOT, dst_inbox, True, owner=os.geteuid())
                    rollback = Path(export(target_store, dst_manager, snapshots)['path'])
                    rollback_id = 'e' * 32
                    rollback_tag = signature(BOT, rollback, rollback_id, key, owner=os.geteuid())
                    try:
                        restore_once(BOT, rollback, src_inbox, src_manager, rollback_id, key, rollback_tag, ledger)
                    except FileExistsError:
                        pass
                    else:
                        raise AssertionError('rollback overwrote the old source inbox')
                    assert source_store.stats()['total'] == 1 and post(src_server, update) == 503
                    safe_id = 'd' * 32
                    safe_tag = signature(BOT, rollback, safe_id, key, owner=os.geteuid())
                    def reverse():
                        return rollback_local(BOT, src_inbox, dst_inbox, src_manager, dst_manager,
                            snapshot, rollback, transfer, tag, safe_id, safe_tag, key, ledger)
                    try:
                        reverse()
                    except BlockingIOError:
                        pass
                    else:
                        raise AssertionError('rollback accepted open inbox handles')
                    source_store.close()
                    target_store.close()
                    interrupted_id = 'c' * 32
                    interrupted_tag = signature(BOT, rollback, interrupted_id, key, owner=os.geteuid())
                    def interrupted():
                        return rollback_local(BOT, src_inbox, dst_inbox, src_manager, dst_manager,
                            snapshot, rollback, transfer, tag, interrupted_id, interrupted_tag, key, ledger)
                    def interrupted_sync(path):
                        if path == src_inbox:
                            raise OSError('interrupted recovery copy sync')
                        return snapshot_sync(path)
                    fault = (patch('t4panel_update_rollback._sync', side_effect=interrupted_sync)
                             if fail_after_replace else
                             patch('t4panel_update_rollback._copy', side_effect=OSError('interrupted copy')))
                    with fault:
                        try:
                            interrupted()
                        except OSError:
                            pass
                        else:
                            raise AssertionError('failed rollback was accepted')
                    try:
                        reverse()
                    except RuntimeError:
                        pass
                    else:
                        raise AssertionError('unresolved rollback did not fence new transfer')
                    try:
                        reconcile_rollback(BOT, src_inbox, dst_inbox, src_manager, dst_manager,
                            snapshot, rollback, transfer, tag, interrupted_id, '0' * 64, key, ledger)
                    except ValueError:
                        pass
                    else:
                        raise AssertionError('unauthenticated rollback reconciliation was accepted')
                    assert not (ledger / f'{BOT}-{interrupted_id}.rollback-complete').exists()
                    assert reconcile_rollback(BOT, src_inbox, dst_inbox, src_manager, dst_manager,
                        snapshot, rollback, transfer, tag, interrupted_id, interrupted_tag, key, ledger)['outcome'] == 'aborted'
                    if fail_after_replace:
                        def interrupted_record(path, content):
                            if path.name.endswith('.rollback-complete'):
                                raise OSError('lost rollback completion')
                            return snapshot_write(path, content)
                        with patch('t4panel_update_rollback._write', side_effect=interrupted_record):
                            try:
                                reverse()
                            except OSError:
                                pass
                            else:
                                raise AssertionError('lost completion was not detected')
                        backup = src_inbox / f'rollback-{BOT}-{safe_id}.before.sqlite3'
                        held = backup.with_suffix('.held')
                        backup.rename(held)
                        try:
                            try:
                                reconcile_rollback(BOT, src_inbox, dst_inbox, src_manager, dst_manager,
                                    snapshot, rollback, transfer, tag, safe_id, safe_tag, key, ledger)
                            except FileNotFoundError:
                                pass
                            else:
                                raise AssertionError('rollback was accepted without its original recovery copy')
                        finally:
                            held.rename(backup)
                        result = reconcile_rollback(BOT, src_inbox, dst_inbox, src_manager, dst_manager,
                            snapshot, rollback, transfer, tag, safe_id, safe_tag, key, ledger)
                        assert result['outcome'] == 'completed'
                    else:
                        result = reverse()
                        assert result['rolledBack'] and Path(result['backup']).is_file()
                    source_store = UpdateStore(BOT, src_inbox, owner=os.geteuid())
                    target_store = UpdateStore(BOT, dst_inbox, owner=os.geteuid())
                    assert source_store.stats()['total'] == 0 and not source_store.enqueue(update)
                    assert target_store.stats()['total'] == 0
                    assert post(src_server, update) == 503 and post(dst_server, update) == 503
                    assert peer.stats()['total'] == 1
                finally:
                    target_store.close()
            finally:
                if origin_db is not None:
                    origin_db.close()
                source_store.close()
                peer.close()
        finally:
            for _manager, _routes, _inbox, server, thread in (source, target):
                server.shutdown()
                thread.join(timeout=5)
                server.server_close()
    print('two-zone inbox fence, authenticated transfer and deduplicated target execution passed')


if __name__ == '__main__':
    run()
    run(fail_after_replace=True)
