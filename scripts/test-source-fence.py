#!/usr/bin/env python3
"""Rehearse staged bot fencing, busy writes, interruption and peer isolation."""
import fcntl
import importlib.util
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from t4panel_source_fence import prepare
from t4panel_access_epoch import _read as read_epoch, set_epoch
from t4panel_update_intake import paused

BOT, PEER = '8863203143', '8973044179'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def rejects(callback, error):
    try:
        callback()
    except error:
        return
    raise AssertionError('unsafe source fence was accepted')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-source-fence-') as name:
        root = Path(name)
        manager, readiness, _runtime, _locks = FIXTURE.fixture(root)
        gate, mutations, inbox, epochs = (root / value for value in ('gate', 'mutations', 'inbox', 'epochs'))
        for directory in (gate, mutations, inbox, epochs):
            directory.mkdir(mode=0o700)
        for bot in (BOT, PEER):
            set_epoch(bot, epochs, None, 1, owner=os.geteuid())
            path = mutations / (bot + '.lock')
            path.touch(mode=0o640)
            path.chmod(0o640)
        manager.stop(PEER, timeout=0)
        set_epoch(PEER, epochs, 1, 2, owner=os.geteuid())
        rejects(lambda: prepare(manager, PEER, 'pizza', 'pasta', 2, 'c' * 32, b'k' * 32,
                                gate, mutations, inbox, epochs, 1), RuntimeError)
        assert not (gate / (PEER + '.denied')).exists()
        manager.start(PEER, timeout=0)
        args = (manager, BOT, 'pizza', 'pasta', 2, 'a' * 32, b'k' * 32, gate, mutations, inbox, epochs, 1)
        manager.start(BOT, timeout=0)
        rejects(lambda: prepare(*args), RuntimeError)
        assert not (gate / (BOT + '.denied')).exists()
        manager.stop(BOT, timeout=0)
        fd = os.open(mutations / (BOT + '.lock'), os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            rejects(lambda: prepare(*args), BlockingIOError)
            assert (gate / (BOT + '.denied')).exists()
            assert not paused(BOT, inbox, owner=os.geteuid())
            rejects(lambda: manager.start(BOT, timeout=0), RuntimeError)
            rejects(lambda: prepare(manager, BOT, 'pizza', 'pasta', 2, 'b' * 32, b'k' * 32,
                                    gate, mutations, inbox, epochs, 1), ValueError)
            assert read_epoch(epochs / (BOT + '.epoch'), os.geteuid()) == 1
        finally:
            os.close(fd)
        with patch('t4panel_source_fence.protect', side_effect=OSError('interrupted')):
            rejects(lambda: prepare(*args), OSError)
        assert paused(BOT, inbox, owner=os.geteuid())
        assert (gate / (BOT + '.denied')).exists()
        result = prepare(*args)
        assert result['proof']['kind'] == 'source_runtime_stopped'
        assert prepare(*args) == result
        rejects(lambda: manager.start(BOT, timeout=0), RuntimeError)
        assert readiness.enabled(PEER) and not (gate / (PEER + '.denied')).exists()
        rejects(lambda: prepare(manager, BOT, 'pizza', 'pasta', 3, 'b' * 32, b'k' * 32,
                                gate, mutations, inbox, epochs, 2), ValueError)
        assert read_epoch(epochs / (BOT + '.epoch'), os.geteuid()) == 2
    print('staged local source fence retains safety across busy and interrupted writes')


if __name__ == '__main__':
    run()
