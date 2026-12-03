#!/usr/bin/env python3
"""Rehearse a bot-scoped inbox handoff across two isolated TLS-connected zones."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from http.server import ThreadingHTTPServer
from threading import Thread

from t4panel_access_epoch import set_epoch
from t4panel_local_updates import LocalUpdates
from t4panel_source_fence import prepare
from t4panel_telegram_close import close_fenced
from t4panel_telegram_closed_capture import capture_closed
from t4panel_telegram_state_snapshot import restore_staged as restore_state
from t4panel_telegram_state_tls import receive_state, send_state
from t4panel_update_intake import set_paused
from t4panel_update_lifecycle import dispatch_guarded
from t4panel_update_snapshot import export
from t4panel_update_snapshot_auth import signature
from t4panel_update_poll_drain import drain
from t4panel_update_store import UpdateStore
from t4panel_update_tls import send_snapshot
from t4panel_update_transfer_ledger import restore_once
import t4panel_webhook_config as webhook_config
import t4panel_webhook_handoff as handoff

BOT = '8863203143'


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TWO = load('two_zones', 'test-update-two-zones.py')
TLS = load('tls_fixture', 'test-update-tls.py')
POLL = load('poll_fixture', 'test-update-poll-drain.py')


class BotAPI(POLL.Handler):
    def do_POST(self):
        if self.server.closed_bot:
            raise AssertionError('closed local Bot API was addressed again')
        if not self.path.endswith('/close'):
            return super().do_POST()
        self.rfile.read(int(self.headers['Content-Length']))
        self.server.closed_bot = True
        content = b'{"ok":true,"result":true}'
        self.send_response(200)
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-migration-e2e-') as name:
        root = Path(name)
        source = TWO.zone(root / 'source')
        target = TWO.zone(root / 'target')
        source_manager, _source_routes, source_inbox, source_server, _source_thread = source
        target_manager, _target_routes, target_inbox, target_server, _target_thread = target
        gate, mutations, epochs, snapshots, incoming, ledger, certs, state_source, state_archives, state_incoming, state_restored = (
            root / part for part in ('gate', 'mutations', 'epochs', 'snapshots', 'incoming', 'ledger', 'certs',
                                     'state-source', 'state-archives', 'state-incoming', 'state-restored'))
        for directory in (gate, mutations, epochs, snapshots, incoming, ledger, certs,
                          state_source, state_archives, state_incoming, state_restored):
            directory.mkdir(mode=0o700)
        lock = mutations / (BOT + '.lock')
        lock.touch(mode=0o640)
        lock.chmod(0o640)
        set_epoch(BOT, epochs, None, 1, owner=os.geteuid())
        polling = ThreadingHTTPServer(('127.0.0.1', 0), BotAPI)
        polling.webhook, polling.updates, polling.lose_response, polling.ignore_offset = (
            '', [{'update_id': 43}, {'update_id': 44}], False, False)
        polling.closed_bot = False
        polling_thread = Thread(target=polling.serve_forever, daemon=True)
        polling_thread.start()
        source_store = target_store = None
        try:
            UpdateStore.provision(BOT, source_inbox, owner=os.geteuid())
            source_manager.start(BOT, timeout=0)
            update = {'update_id': 42, 'message': {'text': 'synthetic'}}
            assert TWO.post(source_server, update) == 200
            assert source_manager.stop(BOT, timeout=0)['state'] == 'stopped'
            target_manager.stop(BOT, timeout=0)
            set_paused(BOT, target_inbox, True, owner=os.geteuid())
            key, transfer = b'k' * 32, 'a' * 32
            assert prepare(source_manager, BOT, 'pizza', 'pasta', 2, transfer, key,
                           gate, mutations, source_inbox, epochs, 1)['proof']['kind'] == 'source_runtime_stopped'
            assert TWO.post(source_server, update) == 503
            source_store = UpdateStore(BOT, source_inbox, owner=os.geteuid())
            client = LocalUpdates(BOT, BOT + ':' + 'A' * 24, port=polling.server_port)
            assert drain(source_store, source_manager, client)['observedEmpty'] and not polling.updates
            # Simulate confirmed withdrawal and bind the close to the same API.
            settings = root / 'source' / 'settings'
            config_path = settings / (BOT + '.json')
            document = json.loads(config_path.read_text())
            document['apiPort'] = polling.server_port
            config_path.write_text(json.dumps(document))
            local, target_url, secret, updates = webhook_config.load(BOT, root=settings, owner=os.geteuid())
            prior = {'schema': 1, 'botId': BOT, 'action': 'withdraw', 'phase': 'confirmed',
                     'operationId': 'b' * 32, 'configTag': handoff.config_tag(local, target_url, secret, updates)}
            journal = source_manager.state_root / ('webhook-' + BOT + '.json')
            journal.write_text(json.dumps(prior))
            journal.chmod(0o600)
            assert close_fenced(source_store, source_manager, transfer, 2, config_root=settings)['phase'] == 'closed'
            assert polling.closed_bot
            # This is synthetic state, not a real Bot API ownership handoff.
            token = BOT + ':' + 'A' * 24
            state_tree = state_source / token
            state_tree.mkdir(mode=0o750)
            (state_tree / 'td.binlog').write_bytes(b'synthetic closed Bot API state')
            (state_tree / 'td.binlog').chmod(0o600)
            state = capture_closed(source_store, source_manager, transfer, 2, key, state_source, state_archives,
                                   service_uid=os.geteuid(), service_gid=os.getegid(), config_root=settings)
            snapshot = Path(export(source_store, source_manager, snapshots)['path'])
            tag = signature(BOT, snapshot, transfer, key, owner=os.geteuid())
            server, client, pins = TLS.certificates(certs)
            state_archive = state_archives / f'telegram-state-{BOT}-{transfer}.tar.gz'
            sent_state, stored_state = TLS.TLS.exchange(server, client,
                lambda secure: send_state(secure, state_archive, BOT, token, transfer, key, state['tag'],
                                          pins[0], owner=os.geteuid(), timeout=10),
                lambda secure: receive_state(secure, state_incoming, BOT, token, transfer, key, pins[1],
                                            owner=os.geteuid(), timeout=10))
            assert not isinstance(sent_state, Exception), f'{sent_state!r}; receiver: {stored_state!r}'
            assert sent_state['stored'] and stored_state['stored']
            staged_state = state_restored / f'telegram-state-{BOT}-{transfer}'
            assert restore_state(BOT, token, transfer, key, state['tag'], state_incoming / state_archive.name,
                                 staged_state, owner=os.geteuid())['staged']
            assert (staged_state / 'tree' / 'td.binlog').read_bytes() == b'synthetic closed Bot API state'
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
            for _ in range(3):
                assert dispatch_guarded(target_store, target_manager, tree_root='/unused', socket_root='/unused',
                    script='bot.php', host='bot.example', secret_token=TWO.SECRET, deliver=deliver)['state'] == 'succeeded'
            assert TWO.post(target_server, update) == 200 and target_store.stats()['total'] == 0
            assert seen == [(BOT, 42), (BOT, 43), (BOT, 44)] and TWO.post(source_server, update) == 503
        finally:
            for store in (source_store, target_store):
                if store is not None:
                    store.close()
            for _manager, _routes, _inbox, server, thread in (source, target):
                server.shutdown()
                thread.join(timeout=5)
                server.server_close()
            polling.shutdown()
            polling_thread.join(timeout=5)
            polling.server_close()
    print('fenced source, encrypted inbox transfer, target restore and single synthetic execution passed')


if __name__ == '__main__':
    run()
