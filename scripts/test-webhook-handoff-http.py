#!/usr/bin/env python3
"""Test webhook handoff over a synthetic local Bot API, with no external traffic."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from multiprocessing import Process
import os
from pathlib import Path
import socket
import tempfile
from t4panel_scheduler_control import control_lock
from threading import Event, Thread

import t4panel_webhook_handoff as handoff
import t4panel_webhook_journal as journal
import t4panel_webhook_lifecycle as coordinator
from functools import partial

coordinated = partial(coordinator.transition, receiver_ready=lambda _bot, **_kwargs: None)
from t4panel_local_webhook import WebhookUnknown

BOTS = ('8863203143', '8973044179')
TARGET = 'http://127.0.0.1:19000/webhook'
SPEC = importlib.util.spec_from_file_location('lifecycle_fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, _format, *args):
        pass

    def do_POST(self):
        bot, method = self.path.removeprefix('/bot').split('/')
        bot = bot.split(':')[0]
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.calls.append((bot, method, payload))
        if method == 'setWebhook':
            self.server.urls[bot] = payload['url']
            result = True
        elif method == 'deleteWebhook':
            assert payload['drop_pending_updates'] is False
            self.server.urls[bot] = ''
            result = True
        elif method == 'getWebhookInfo':
            if self.server.fail_info:
                self.send_response(503)
                self.end_headers()
                return
            result = {'url': self.server.urls[bot], 'pending_update_count': 3}
        else:
            raise AssertionError('unexpected API method')
        if self.server.disconnect_next and method in ('setWebhook', 'deleteWebhook'):
            self.server.disconnect_next = False
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        if self.server.hold_next and method in ('setWebhook', 'deleteWebhook'):
            self.server.hold_next = False
            self.server.applied.set()
            if not self.server.release.wait(10):
                return
        body = json.dumps({'ok': True, 'result': result}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


def crash_during_withdrawal(server, root, config):
    state = root / 'crash-state'
    state.mkdir(mode=0o755)
    server.urls[BOTS[0]] = TARGET
    server.hold_next = True
    server.applied.clear()
    server.release.clear()
    process = Process(target=handoff.run, args=(BOTS[0], 'withdraw', state),
                      kwargs={'config_root': config})
    process.start()
    try:
        assert server.applied.wait(10), 'local API did not apply withdrawal'
        process.kill()
        process.join(10)
        assert not process.is_alive() and process.exitcode != 0
        assert journal.read(BOTS[0], state)['phase'] == 'mutating'
        count = len([call for call in server.calls if call[0] == BOTS[0] and call[1] == 'deleteWebhook'])
        try:
            handoff.run(BOTS[0], 'withdraw', state, config_root=config)
        except handoff.HandoffPending:
            pass
        else:
            raise AssertionError('crashed webhook mutation was retried')
        assert len([call for call in server.calls if call[0] == BOTS[0] and call[1] == 'deleteWebhook']) == count
        assert server.urls[BOTS[1]] == TARGET
    finally:
        server.release.set()
        if process.is_alive():
            process.kill()
            process.join(10)


def run():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.urls = {BOTS[0]: TARGET, BOTS[1]: TARGET}
    server.calls = []
    server.disconnect_next = False
    server.fail_info = False
    server.hold_next = False
    server.applied, server.release = Event(), Event()
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix='t4panel-webhook-http-') as name:
            root = Path(name)
            state, config = root / 'state', root / 'config'
            state.mkdir(mode=0o755)
            config.mkdir(mode=0o700)
            for bot in BOTS:
                path = config / (bot + '.json')
                path.write_text(json.dumps({'schema': 1, 'botId': bot, 'token': bot + ':' + 'A' * 24,
                    'target': TARGET, 'apiHost': '127.0.0.1', 'apiPort': server.server_port}))
                path.chmod(0o600)
            marker = state / (BOTS[0] + '.migration-intent')
            marker.touch(mode=0o600)
            for action in ('attach', 'withdraw'):
                try:
                    handoff.run(BOTS[0], action, state, config_root=config)
                except RuntimeError as error:
                    assert 'fenced for migration' in str(error)
                else:
                    raise AssertionError('fenced webhook call was accepted')
            assert server.calls == []
            marker.unlink()
            with control_lock(BOTS[0], root=state):
                try:
                    handoff.run(BOTS[0], 'withdraw', state, config_root=config)
                except RuntimeError as error:
                    assert 'busy' in str(error)
                else:
                    raise AssertionError('concurrent webhook operation was accepted')
            assert server.calls == []
            assert handoff.run(BOTS[0], 'withdraw', state, config_root=config)['phase'] == 'confirmed'
            assert server.urls[BOTS[0]] == '' and server.urls[BOTS[1]] == TARGET
            assert journal.read(BOTS[1], state) is None
            assert handoff.run(BOTS[0], 'attach', state, config_root=config)['phase'] == 'confirmed'
            assert server.urls[BOTS[0]] == TARGET and server.urls[BOTS[1]] == TARGET
            assert all(payload.get('drop_pending_updates') is False
                       for _bot, method, payload in server.calls if method in ('setWebhook', 'deleteWebhook'))
            server.disconnect_next = True
            try:
                handoff.run(BOTS[1], 'withdraw', state, config_root=config)
            except WebhookUnknown:
                pass
            else:
                raise AssertionError('lost webhook response was accepted')
            assert server.urls[BOTS[1]] == '' and journal.read(BOTS[1], state)['phase'] == 'mutating'
            previous_calls = len([call for call in server.calls if call[0] == BOTS[1] and call[1] == 'deleteWebhook'])
            try:
                handoff.run(BOTS[1], 'withdraw', state, config_root=config)
            except handoff.HandoffPending:
                pass
            else:
                raise AssertionError('uncertain withdrawal was accepted')
            assert len([call for call in server.calls if call[0] == BOTS[1] and call[1] == 'deleteWebhook']) == previous_calls
            assert server.urls[BOTS[0]] == TARGET
            class Lifecycle:
                state_root = state
                calls = []

                def _operation_lock(self, bot, *, blocking=True):
                    return os.open(state / (bot + '.lock'), os.O_CREAT | os.O_RDWR, 0o600)

                def _stop_locked(self, _bot, _timeout):
                    self.calls.append(('stop', _bot))
                    return {'state': 'stopped', 'draining': True, 'publicRoute': 'disabled'}

                def _start_with_webhook_locked(self, _bot, _timeout, attach):
                    self.calls.append(('start', _bot))
                    attach()
                    return {'state': 'running', 'draining': False, 'publicRoute': 'enabled'}

            lifecycle = Lifecycle()
            try:
                coordinated(BOTS[1], 'start', state, lifecycle, config_root=config)
            except handoff.HandoffPending:
                pass
            else:
                raise AssertionError('lifecycle changed during uncertain webhook withdrawal')
            assert lifecycle.calls == []
            assert coordinated(BOTS[0], 'stop', state, lifecycle, config_root=config)['state'] == 'stopped'
            assert server.urls[BOTS[0]] == ''
            assert coordinated(BOTS[0], 'start', state, lifecycle, config_root=config)['state'] == 'running'
            assert server.urls[BOTS[0]] == TARGET and server.urls[BOTS[1]] == ''
            real = root / 'real'
            real.mkdir(mode=0o755)
            manager, readiness, _runtime, _locks = FIXTURE.fixture(real)
            server.urls[BOTS[0]], server.urls[BOTS[1]] = TARGET, TARGET
            assert coordinated(BOTS[0], 'stop', real / 'state', manager, config_root=config)['state'] == 'stopped'
            assert server.urls[BOTS[0]] == '' and readiness.enabled(BOTS[1])
            assert coordinated(BOTS[0], 'start', real / 'state', manager, config_root=config)['state'] == 'running'
            assert server.urls[BOTS[0]] == TARGET and server.urls[BOTS[1]] == TARGET
            path = config / (BOTS[0] + '.json')
            changed = json.loads(path.read_text())
            changed['target'] = 'http://127.0.0.1:19001/new'
            path.write_text(json.dumps(changed))
            try:
                coordinated(BOTS[0], 'stop', real / 'state', manager, config_root=config)
            except handoff.HandoffPending:
                pass
            else:
                raise AssertionError('changed webhook configuration was accepted')
            assert manager.state(BOTS[0])['state'] == 'running' and readiness.enabled(BOTS[0])
            changed['target'] = TARGET
            path.write_text(json.dumps(changed))
            for url in ('http://127.0.0.1:19000/foreign', ''):
                server.urls[BOTS[0]] = url
                try:
                    coordinated(BOTS[0], 'stop', real / 'state', manager, config_root=config)
                except handoff.HandoffPending:
                    pass
                else:
                    raise AssertionError('unexpected webhook state was accepted')
                assert manager.state(BOTS[0])['state'] == 'running' and readiness.enabled(BOTS[0])
            server.urls[BOTS[0]] = TARGET
            server.fail_info = True
            try:
                coordinated(BOTS[0], 'stop', real / 'state', manager, config_root=config)
            except WebhookUnknown:
                pass
            else:
                raise AssertionError('unavailable local webhook status was accepted')
            assert manager.state(BOTS[0])['state'] == 'running' and readiness.enabled(BOTS[0])
            server.fail_info = False
            assert coordinated(BOTS[0], 'stop', real / 'state', manager, config_root=config)['state'] == 'stopped'
            server.disconnect_next = True
            try:
                coordinated(BOTS[0], 'start', real / 'state', manager, config_root=config)
            except WebhookUnknown:
                pass
            else:
                raise AssertionError('lost attachment response was accepted')
            assert manager.state(BOTS[0])['state'] == 'starting' and manager.state(BOTS[0])['draining']
            assert server.urls[BOTS[0]] == TARGET and server.urls[BOTS[1]] == TARGET
            previous_calls = len([call for call in server.calls if call[0] == BOTS[0] and call[1] == 'setWebhook'])
            try:
                coordinated(BOTS[0], 'start', real / 'state', manager, config_root=config)
            except handoff.HandoffPending:
                pass
            else:
                raise AssertionError('uncertain attachment was retried')
            assert len([call for call in server.calls if call[0] == BOTS[0] and call[1] == 'setWebhook']) == previous_calls
            assert manager.state(BOTS[0])['state'] == 'starting' and readiness.enabled(BOTS[1])
            crash_during_withdrawal(server, root, config)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    print('loopback webhook handoff and peer isolation passed')


if __name__ == '__main__':
    run()
