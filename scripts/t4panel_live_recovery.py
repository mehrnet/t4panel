#!/usr/bin/env python3
"""Capture one fenced test bot while the verified shared agent stays running."""
import fcntl
import os
from pathlib import Path
import stat
from contextlib import nullcontext

import t4panel_recovery_capture as capture
from t4panel_live_agent_identity import AgentIdentity
from t4panel_mutation_fence_seal import verify as verify_seal
from t4panel_write_transfer_io import Journal

APPROVED = {'8863203143', '8973044179'}


def verify_fence_root(root, directory):
    root = Path(root)
    if not root.is_absolute() or os.path.realpath(root) != str(root):
        raise ValueError('unsafe mutation fence path')
    for path in (root, *root.parents):
        info = path.lstat()
        sticky = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
                or (info.st_mode & 0o022 and (path == root or not sticky))):
            raise ValueError('unsafe mutation fence ancestor')
    opened, current = os.fstat(directory), root.lstat()
    if (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
        raise ValueError('mutation fence directory changed')


def open_fence(root, bot):
    root = Path(root)
    if not root.is_absolute() or os.path.realpath(root) != str(root):
        raise ValueError('unsafe mutation fence path')
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        verify_fence_root(root, directory)
        fd = os.open(bot + '.lock', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o640 or info.st_dev != os.fstat(directory).st_dev):
                raise ValueError('unsafe mutation fence lock')
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            verify_seal(directory, bot, info, 0)
            return directory, fd
        except BaseException:
            os.close(fd)
            raise
    except BaseException:
        os.close(directory)
        raise


class AgentJournal(Journal):
    def __init__(self, path, owner, identity):
        super().__init__(path, owner)
        self.identity = identity

    def acquire_lock(self):
        self.identity.verify(self.lock)

    def check_root(self):
        super().check_root()
        self.identity.verify(self.lock)


def capture_live(bot, source, target, epoch, operation, key_path, journal_path, owner,
                 worktree, database, credentials, destination, *, unit, expected_agent, fences,
                 required_roots=None, required_zone=None, before_publish=lambda: None, after_capture=lambda _result: None,
                 before_capture=lambda: None, capture_scope=nullcontext, required_registry=None, required_socket=None,
                 required_worktree=None):
    """The caller must fence PHP, cron, external writers and Telegram separately."""
    if bot not in APPROVED:
        raise ValueError('unsupported test bot')
    identity = AgentIdentity(unit, expected_agent, journal_path, fences, owner, required_roots, required_zone,
                             required_registry, required_socket, required_worktree)
    directory_fd, fence = open_fence(fences, bot)
    try:
        held = {}
        def open_journal(path, uid):
            result = AgentJournal(path, uid, identity)
            held['journal'] = result
            return result
        def verify_agent():
            verify_fence_root(fences, directory_fd)
            verify_seal(directory_fd, bot, os.fstat(fence), 0)
            identity.verify(held['journal'].lock)
            verify_fence_root(fences, directory_fd)
        def verify():
            verify_agent()
            before_publish()
        def prepare():
            verify_agent()
            before_capture()
        return capture.capture(bot, source, target, epoch, operation, key_path, journal_path, owner,
                               worktree, database, credentials, destination, open_journal=open_journal,
                               before_publish=verify, after_capture=after_capture, before_capture=prepare,
                               capture_scope=capture_scope)
    finally:
        os.close(fence)
        os.close(directory_fd)
