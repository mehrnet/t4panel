#!/usr/bin/env python3
"""Observe enrolled session state while the selected bot's lock is held."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path

import t4panel_session_transfer_state as state
from t4panel_held_flock import verify as lock_held


def stamp(info):
    return (info.st_dev, info.st_ino, info.st_uid, info.st_gid, info.st_mode, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


class SessionObservation:
    def __init__(self, root, seals, bot, owner):
        self.root, self.seals, self.bot, self.owner = Path(root), Path(seals), bot, owner
        if (self.root == self.seals or self.root in self.seals.parents or self.seals in self.root.parents):
            raise ValueError('session state and seals must be separate')
        self.parent = self.lock = self.value = self.state_fd = self.state_stamp = None

    def verify(self):
        if self.parent is None:
            raise RuntimeError('session observation is not active')
        state.verify_seal(self.seals, self.bot)
        named = state.directory(self.root, self.owner, 0o700)
        try:
            opened, current = os.fstat(self.parent), os.fstat(named)
            if (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
                raise ValueError('session directory changed during backup')
            check = state.open_file(named, self.bot + '.lock', self.owner, 0o600, 0, group=opened.st_gid)
            try:
                observed, held = os.fstat(check), os.fstat(self.lock)
                if (observed.st_dev, observed.st_ino) != (held.st_dev, held.st_ino):
                    raise ValueError('session lock changed during backup')
            finally:
                os.close(check)
        finally:
            os.close(named)
        lock_held(self.lock)
        current = os.stat(self.bot + '.cutoff', dir_fd=self.parent, follow_symlinks=False)
        if (stamp(current) != self.state_stamp or stamp(os.fstat(self.state_fd)) != self.state_stamp
                or state.state(self.parent, self.bot, self.owner) != self.value):
            raise RuntimeError('session state changed during backup')

    @contextmanager
    def observe(self):
        if self.parent is not None:
            raise RuntimeError('session observation is already active')
        state.verify_seal(self.seals, self.bot)
        parent = state.directory(self.root, self.owner, 0o700)
        lock = pinned = None
        try:
            lock = state.open_file(parent, self.bot + '.lock', self.owner, 0o600, 0,
                os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, os.fstat(parent).st_gid)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.parent, self.lock = parent, lock
            pinned = state.open_file(parent, self.bot + '.cutoff', self.owner, 0o600, 42,
                                     group=os.fstat(parent).st_gid)
            self.state_fd, self.state_stamp = pinned, stamp(os.fstat(pinned))
            self.value = state.state(parent, self.bot, self.owner)
            state.sync_state(parent, self.bot, self.owner)
            self.verify()
            yield self
            self.verify()
        finally:
            self.parent = self.lock = self.value = self.state_fd = self.state_stamp = None
            if pinned is not None:
                os.close(pinned)
            if lock is not None:
                os.close(lock)
            os.close(parent)
