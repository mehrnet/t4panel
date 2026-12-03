#!/usr/bin/env python3
"""Rehearse a bot-scoped inbox handoff across two isolated TLS-connected zones."""
import importlib.util
import os
from pathlib import Path
import tempfile

from t4panel_access_epoch import set_epoch
from t4panel_source_fence import prepare
from t4panel_update_intake import set_paused
from t4panel_update_lifecycle import dispatch_guarded
from t4panel_update_snapshot import export
from t4panel_update_snapshot_auth import signature
from t4panel_update_store import UpdateStore
from t4panel_update_tls import send_snapshot
from t4panel_update_transfer_ledger import restore_once

BOT = '8863203143'


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TWO = load('two_zones', 'test-update-two-zones.py')
TLS = load('tls_fixture', 'test-update-tls.py')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-migration-e2e-') as name:
        root = Path(name)
        source = TWO.zone(root / 'source')
        target = TWO.zone(root / 'target')
        source_manager, _source_routes, source_inbox, source_server, _source_thread = source
        target_manager, _target_routes, target_inbox, target_server, _target_thread = target
        gate, mutations, epochs, snapshots, incoming, ledger, certs = (root / part for part in
            ('gate', 'mutations', 'epochs', 'snapshots', 'incoming', 'ledger', 'certs'))
        for directory in (gate, mutations, epochs, snapshots, incoming, ledger, certs):
            directory.mkdir(mode=0o700)
        lock = mutations / (BOT + '.lock')
        lock.touch(mode=0o640)
        lock.chmod(0o640)
        set_epoch(BOT, epochs, None, 1, owner=os.geteuid())
        source_store = target_store = None
        try:
            UpdateStore.provision(BOT, source_inbox, owner=os.geteuid())
            source_manager.start(BOT, timeout=0)
            update = {'update_id': 42, 'message': {'text': 'synthetic'}}
            assert TWO.post(source_server, update) == 200
            assert source_manager.stop(BOT, timeout=0)['state'] == 'stopped'
            target_manager.stop(BOT, timeout=0)
            set_paused(BOT, target_inbox, True, owner=os.geteuid())
            key, transfer = b'k' * 32, 'f' * 32
            assert prepare(source_manager, BOT, 'pizza', 'pasta', 2, 'a' * 32, key,
                           gate, mutations, source_inbox, epochs, 1)['proof']['kind'] == 'source_runtime_stopped'
            assert TWO.post(source_server, update) == 503
            source_store = UpdateStore(BOT, source_inbox, owner=os.geteuid())
            snapshot = Path(export(source_store, source_manager, snapshots)['path'])
            tag = signature(BOT, snapshot, transfer, key, owner=os.geteuid())
            server, client, pins = TLS.certificates(certs)
            def sender(secure, pin):
                return send_snapshot(secure, snapshot, BOT, transfer, key, tag, pin,
                                     owner=os.geteuid(), timeout=10)
            failed, rejected = TLS.exchange(server, client, pins, incoming, BOT, sender, client_pin='0' * 64)
            assert isinstance(failed, ValueError) and isinstance(rejected, Exception)
            assert TWO.post(source_server, update) == 503
            sent, stored = TLS.exchange(server, client, pins, incoming, BOT, sender)
            assert sent['stored'] and stored['stored']
            assert restore_once(BOT, Path(stored['path']), target_inbox, target_manager,
                                transfer, key, tag, ledger)['restored']
            try:
                source_manager.start(BOT, timeout=0)
            except RuntimeError:
                pass
            else:
                raise AssertionError('fenced source restarted')
            set_paused(BOT, target_inbox, False, owner=os.geteuid())
            target_manager.start(BOT, timeout=0)
            assert TWO.post(target_server, update) == 200
            target_store = UpdateStore(BOT, target_inbox, owner=os.geteuid())
            seen = []
            def deliver(bot, _trees, _sockets, _script, payload, **_kwargs):
                seen.append((bot, payload['update_id']))
                return 200
            assert dispatch_guarded(target_store, target_manager, tree_root='/unused', socket_root='/unused',
                script='bot.php', host='bot.example', secret_token=TWO.SECRET, deliver=deliver)['state'] == 'succeeded'
            assert TWO.post(target_server, update) == 200 and target_store.stats()['total'] == 0
            assert seen == [(BOT, 42)] and TWO.post(source_server, update) == 503
        finally:
            for store in (source_store, target_store):
                if store is not None:
                    store.close()
            for _manager, _routes, _inbox, server, thread in (source, target):
                server.shutdown()
                thread.join(timeout=5)
                server.server_close()
    print('fenced source, encrypted inbox transfer, target restore and single synthetic execution passed')


if __name__ == '__main__':
    run()
