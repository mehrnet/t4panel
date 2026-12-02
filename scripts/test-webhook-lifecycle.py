#!/usr/bin/env python3
"""Exercise isolated lifecycle ordering and failure behavior."""
from pathlib import Path
import importlib.util
import tempfile

import t4panel_webhook_lifecycle as coordinator

BOT, PEER = '8863203143', '8973044179'
SPEC = importlib.util.spec_from_file_location('lifecycle_fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


class Lifecycle:
    def __init__(self):
        self.events = []
        self.states = {BOT: 'running', PEER: 'running'}

    def stop(self, bot):
        self.events.append(('stop', bot))
        self.states[bot] = 'stopped'
        return {'state': 'stopped', 'draining': True, 'publicRoute': 'disabled'}

    def start(self, bot):
        self.events.append(('start', bot))
        self.states[bot] = 'running'
        return {'state': 'running', 'draining': False, 'publicRoute': 'enabled'}


def run():
    with tempfile.TemporaryDirectory(prefix='webhook-lifecycle-') as name:
        root = Path(name)
        root.chmod(0o755)
        lifecycle = Lifecycle()
        fail = [False]

        def webhook(bot, action, _root, *, config_root):
            lifecycle.events.append((action, bot))
            if fail[0]:
                raise RuntimeError('uncertain webhook')
            return {'phase': 'confirmed'}

        def transition(action):
            return coordinator.transition(BOT, action, root, lifecycle, config_root=root, webhook=webhook)

        with coordinator.coordination_lock(BOT, root):
            try:
                transition('stop')
            except BlockingIOError:
                pass
            else:
                raise AssertionError('concurrent transition accepted')
            with coordinator.coordination_lock(PEER, root):
                pass
        fail[0] = True
        try:
            transition('stop')
        except RuntimeError:
            pass
        else:
            raise AssertionError('uncertain webhook withdrawal accepted')
        assert lifecycle.events == [('stop', BOT), ('withdraw', BOT)]
        assert lifecycle.states == {BOT: 'stopped', PEER: 'running'}
        fail[0] = False
        assert transition('stop')['state'] == 'stopped'
        assert transition('start')['state'] == 'running'
        assert lifecycle.events[-2:] == [('start', BOT), ('attach', BOT)]
        fail[0] = True
        try:
            transition('start')
        except RuntimeError:
            pass
        else:
            raise AssertionError('uncertain webhook attach accepted')
        assert lifecycle.states == {BOT: 'running', PEER: 'running'}
        try:
            coordinator.transition('7654321098', 'stop', root, lifecycle, config_root=root, webhook=webhook)
        except ValueError:
            pass
        else:
            raise AssertionError('unapproved bot accepted')
        lifecycle.stop = lambda _bot: {'state': 'stopped', 'draining': True, 'publicRoute': 'enabled'}
        before = list(lifecycle.events)
        try:
            transition('stop')
        except RuntimeError:
            pass
        else:
            raise AssertionError('webhook withdrawal accepted while route remains enabled')
        assert lifecycle.events == before
    actual_lifecycle()
    print('isolated webhook lifecycle order and peer isolation passed')


def actual_lifecycle():
    with tempfile.TemporaryDirectory(prefix='webhook-lifecycle-real-') as name:
        root = Path(name)
        manager, readiness, _runtime, _locks = FIXTURE.fixture(root)
        events = []

        def webhook(bot, action, _root, *, config_root):
            state = manager.state(bot)
            events.append((action, state['state'], state['publicRoute'], state['draining']))
            assert readiness.enabled(PEER)
            return {'phase': 'confirmed'}

        coordinator.transition(BOT, 'stop', root / 'state', manager, config_root=root, webhook=webhook)
        coordinator.transition(BOT, 'start', root / 'state', manager, config_root=root, webhook=webhook)
        assert events == [('withdraw', 'stopped', 'disabled', True),
                          ('attach', 'running', 'enabled', False)]


if __name__ == '__main__':
    run()
