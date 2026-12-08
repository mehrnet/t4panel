#!/usr/bin/env python3
"""Exercise active-write and replaced-fence capture boundaries in the CI fixture."""
import fcntl
import os
from threading import Event, Thread
import time
from unittest.mock import patch


def active_write(root, base, binary_hash, paths, fixture):
    tracked, bot = fixture.TRACKED, fixture.BOT
    token, operation = tracked.grant(bot), 'd' * 32
    code, body = tracked.submit(base, token, operation, "UPDATE items SET value=CONCAT('slow',SLEEP(8)) WHERE id=1")
    tracked.worktrees.expect(code, 202, body)
    for _ in range(100):
        fd = os.open(root / 'fences' / (bot + '.lock'), os.O_RDONLY | os.O_CLOEXEC)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                break
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
        time.sleep(0.05)
    else:
        raise AssertionError('agent did not hold the target fence during the write')
    fixture.denied(lambda: fixture.take(root, binary_hash, paths, 'active-write'))
    assert not (paths[3] / 'active-write').exists()
    assert tracked.await_status(base, operation, token, 'completed')['affectedRows'] == 1


def replaced_fence(root, binary_hash, paths, fixture):
    started, release, result = Event(), Event(), []
    original = fixture.live.capture.backup.create
    fences, previous = root / 'fences', root / 'fences.previous'
    def held_backup(*args, **kwargs):
        started.set()
        if not release.wait(15):
            raise TimeoutError('capture fixture was not released')
        return original(*args, **kwargs)
    def task():
        try:
            result.append(fixture.take(root, binary_hash, paths, 'replaced-fence'))
        except Exception as error:
            result.append(error)
    with patch.object(fixture.live.capture.backup, 'create', side_effect=held_backup):
        worker = Thread(target=task, daemon=True)
        worker.start()
        moved = False
        try:
            if not started.wait(15):
                if result and isinstance(result[0], Exception):
                    raise result[0]
                raise AssertionError('capture did not acquire the target fence')
            fences.rename(previous)
            moved = True
            fences.mkdir(mode=0o750)
            release.set()
            worker.join(timeout=30)
            assert not worker.is_alive() and len(result) == 1
            assert isinstance(result[0], ValueError) and str(result[0]) == 'mutation fence directory changed'
            assert not (paths[3] / 'replaced-fence').exists()
        finally:
            release.set()
            worker.join(timeout=30)
            if moved:
                if fences.exists():
                    fences.rmdir()
                previous.rename(fences)
