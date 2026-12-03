#!/usr/bin/env python3
"""Exercise isolated lifecycle ordering and failure behavior."""
from pathlib import Path
import fcntl
import importlib.util
import os
import tempfile

import t4panel_webhook_lifecycle as coordinator
from functools import partial

coordinated = partial(coordinator.transition, receiver_ready=lambda _bot, **_kwargs: None)
from t4panel_scheduler_control import control_lock

BOT, PEER = '8863203143', '8973044179'
SPEC = importlib.util.spec_from_file_location('lifecycle_fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


class Lifecycle:
    def __init__(self, root):
        self.state_root = root
        self.events = []
        self.states = {BOT: 'running', PEER: 'running'}

    def _operation_lock(self, bot, *, blocking=True):
        fd = os.open(self.state_root / (bot + '.lock'), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            return fd
        except BaseException:
            os.close(fd)
            raise

    def _stop_locked(self, bot, _timeout):
        self.events.append(('stop', bot))
        self.states[bot] = 'stopped'
        return {'state': 'stopped', 'draining': True, 'publicRoute': 'disabled'}

    def _start_with_webhook_locked(self, bot, _timeout, attach):
        self.events.append(('start', bot))
        self.states[bot] = 'starting'
        attach()
        self.states[bot] = 'running'
        return {'state': 'running', 'draining': False, 'publicRoute': 'enabled'}


def run():
    with tempfile.TemporaryDirectory(prefix='webhook-lifecycle-') as name:
        root = Path(name)
        root.chmod(0o755)
        lifecycle = Lifecycle(root)
        fail = [False]

        def webhook(bot, action, _root, *, config_root):
            lifecycle.events.append((action, bot))
            if fail[0]:
                raise RuntimeError('uncertain webhook')
            return {'phase': 'confirmed'}

        def transition(action):
            return coordinated(BOT, action, root, lifecycle, config_root=root, webhook=webhook,
                                          preflight=lambda *_args, **_kwargs: None)

        def unavailable(_bot, **_kwargs):
            raise RuntimeError('receiver unavailable')

        marker = root / (BOT + '.migration-intent')
        marker.touch()
        for action in ('start', 'stop'):
            try:
                transition(action)
            except RuntimeError as error:
                assert 'fenced for migration' in str(error)
            else:
                raise AssertionError('migration-fenced webhook preflight was accepted')
        assert lifecycle.events == []
        marker.unlink()
        try:
            coordinator.transition(BOT, 'start', root, lifecycle, config_root=root, webhook=webhook,
                                   preflight=lambda *_args, **_kwargs: None, receiver_ready=unavailable)
        except RuntimeError as error:
            assert 'receiver unavailable' in str(error)
        else:
            raise AssertionError('unready receiver was accepted')
        assert lifecycle.events == []

        with control_lock(BOT, root=root):
            try:
                transition('stop')
            except RuntimeError as error:
                assert 'busy' in str(error)
            else:
                raise AssertionError('concurrent scheduler control accepted')
            with control_lock(PEER, root=root):
                pass
        assert lifecycle.events == []
        with coordinator.coordination_lock(BOT, root, lifecycle):
            try:
                transition('stop')
            except BlockingIOError:
                pass
            else:
                raise AssertionError('concurrent transition accepted')
            with coordinator.coordination_lock(PEER, root, lifecycle):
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
        assert lifecycle.states == {BOT: 'starting', PEER: 'running'}
        try:
            coordinated('7654321098', 'stop', root, lifecycle, config_root=root, webhook=webhook)
        except ValueError:
            pass
        else:
            raise AssertionError('unapproved bot accepted')
        lifecycle._stop_locked = lambda _bot, _timeout: {'state': 'stopped', 'draining': True, 'publicRoute': 'enabled'}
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

        operation = manager._operation_lock(BOT)
        try:
            try:
                coordinated(BOT, 'stop', root / 'state', manager, config_root=root, webhook=webhook,
                                       preflight=lambda *_args, **_kwargs: None)
            except BlockingIOError:
                pass
            else:
                raise AssertionError('standalone lifecycle operation was not serialized')
        finally:
            os.close(operation)
        coordinated(BOT, 'stop', root / 'state', manager, config_root=root, webhook=webhook,
                               preflight=lambda *_args, **_kwargs: None)
        coordinated(BOT, 'start', root / 'state', manager, config_root=root, webhook=webhook,
                               preflight=lambda *_args, **_kwargs: None)
        assert events == [('withdraw', 'stopped', 'disabled', True),
                          ('attach', 'starting', 'enabled', True)]
        coordinated(BOT, 'stop', root / 'state', manager, config_root=root, webhook=webhook,
                               preflight=lambda *_args, **_kwargs: None)
        for path in (root / 'locks' / f't4panel-{BOT}-php.lock', root / 'runtime' / BOT / 'execution.lock'):
            held_fd = os.open(path, os.O_RDONLY)
            try:
                fcntl.flock(held_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    manager._start_with_webhook_locked(BOT, 0, lambda: (_ for _ in ()).throw(
                        AssertionError('attached before work drained')))
                except TimeoutError:
                    pass
                else:
                    raise AssertionError('start did not wait for running work')
                assert manager.state(BOT)['state'] == 'starting' and manager.state(BOT)['draining']
                assert readiness.enabled(PEER)
            finally:
                os.close(held_fd)

        def uncertain(_bot, _action, _root, *, config_root):
            raise RuntimeError('uncertain webhook')

        try:
            coordinated(BOT, 'start', root / 'state', manager, config_root=root, webhook=uncertain,
                                   preflight=lambda *_args, **_kwargs: None)
        except RuntimeError as error:
            assert 'uncertain webhook' in str(error)
        else:
            raise AssertionError('uncertain attachment was accepted')
        assert manager.state(BOT)['state'] == 'starting'
        assert manager.state(BOT)['draining'] is True
        assert readiness.enabled(PEER)


if __name__ == '__main__':
    run()
