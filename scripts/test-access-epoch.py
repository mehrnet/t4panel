#!/usr/bin/env python3
"""Exercise atomic epoch provisioning, competing writes and interrupted sync."""
import os
from pathlib import Path
import tempfile
from threading import Barrier, Thread
from unittest.mock import patch

from t4panel_access_epoch import _read, set_epoch

BOT, PEER = '8863203143', '8973044179'


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-epochs-') as name:
        root = Path(name)
        owner = os.geteuid()
        assert set_epoch(BOT, root, None, 1, owner=owner)['epoch'] == 1
        assert set_epoch(PEER, root, None, 7, owner=owner)['epoch'] == 7
        barrier, results = Barrier(2), []
        def claim():
            barrier.wait()
            try:
                results.append(set_epoch(BOT, root, 1, 2, owner=owner)['epoch'])
            except (RuntimeError, BlockingIOError):
                results.append(None)
        threads = [Thread(target=claim) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
            assert not thread.is_alive()
        assert sorted(results, key=lambda value: value or 0) == [None, 2]
        assert _read(root / (BOT + '.epoch'), owner) == 2
        assert _read(root / (PEER + '.epoch'), owner) == 7
        try:
            set_epoch(BOT, root, 2, 1, owner=owner)
        except ValueError:
            pass
        else:
            raise AssertionError('epoch downgrade was accepted')
        original_fsync = os.fsync
        calls = []
        def interrupted(fd):
            calls.append(fd)
            if len(calls) == 2:
                raise OSError('simulated directory sync failure')
            return original_fsync(fd)
        with patch('t4panel_access_epoch.os.fsync', side_effect=interrupted):
            try:
                set_epoch(BOT, root, 2, 3, owner=owner)
            except OSError:
                pass
            else:
                raise AssertionError('failed sync was reported as durable')
        assert _read(root / (BOT + '.epoch'), owner) == 3
        try:
            set_epoch(BOT, root, 2, 3, owner=owner)
        except RuntimeError:
            pass
        else:
            raise AssertionError('stale epoch write was accepted after interruption')
    print('epoch CAS, concurrent writers, peer isolation and interrupted sync passed')


if __name__ == '__main__':
    run()
