#!/usr/bin/env python3
"""Capture a bounded, private tail of a tracked scheduler job's output."""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import pwd
import re
import select
import stat
import time


ROOT = Path("/var/log/t4panel-scheduler-output")
BOT = re.compile(r"[1-9][0-9]{0,19}\Z", re.ASCII)
LIMIT = 16 * 1024
FLAGS = os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK


def open_log(bot, root=ROOT):
    if not isinstance(bot, str) or BOT.fullmatch(bot) is None:
        raise ValueError("invalid scheduler bot ID")
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | FLAGS)
    try:
        info = os.fstat(directory)
        if (info.st_uid != 0 or info.st_gid != os.getegid() or info.st_mode & 0o022):
            raise ValueError("unsafe scheduler output directory")
        name = f"{bot}.cron.log"
        try:
            fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | FLAGS, 0o640, dir_fd=directory)
            created = True
        except FileExistsError:
            fd = os.open(name, os.O_RDWR | FLAGS, dir_fd=directory)
            created = False
        try:
            if created:
                os.fchmod(fd, 0o640)
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != os.getegid()
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o640
                    or info.st_size > LIMIT):
                raise ValueError("unsafe scheduler output file")
            return fd
        except BaseException:
            os.close(fd)
            raise
    finally:
        os.close(directory)


def flush(fd, data):
    try:
        written = 0
        while written < len(data):
            count = os.pwrite(fd, data[written:], written)
            if count <= 0:
                return
            written += count
        os.ftruncate(fd, len(data))
    except OSError:
        # A logging failure must never terminate or block a running bot.
        pass


def drain(reader, log):
    try:
        try:
            data = bytearray(os.pread(log, LIMIT, 0))
        except OSError:
            data = bytearray()
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        data.extend(f"\n[{stamp}] scheduled run\n".encode("ascii"))
        data = data[-LIMIT:]
        flush(log, data)
        next_flush = time.monotonic() + 1
        dirty = False
        while True:
            try:
                ready, _, _ = select.select([reader], [], [], 0.2)
            except InterruptedError:
                continue
            if ready:
                try:
                    chunk = os.read(reader, 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    break
                data.extend(chunk)
                data = data[-LIMIT:]
                dirty = True
            if dirty and time.monotonic() >= next_flush:
                flush(log, data)
                next_flush = time.monotonic() + 1
                dirty = False
        if dirty:
            flush(log, data)
    finally:
        os.close(reader)
        os.close(log)


def collector(reader, writer, log, ready, account):
    try:
        os.close(writer)
        null = os.open('/dev/null', os.O_RDWR | os.O_CLOEXEC)
        for descriptor in (0, 1, 2):
            os.dup2(null, descriptor)
        keep = {reader, log, ready}
        for name in os.listdir('/proc/self/fd'):
            descriptor = int(name)
            if descriptor > 2 and descriptor not in keep:
                try:
                    os.close(descriptor)
                except OSError:
                    pass
        os.setgroups([])
        os.setgid(account.pw_gid)
        os.setuid(account.pw_uid)
        os.write(ready, b'1')
        os.close(ready)
        drain(reader, log)
    except BaseException:
        os._exit(1)
    os._exit(0)


class Capture:
    def __init__(self, bot, root, collector_account):
        self.saved = []
        self.pid = None
        self.reader = self.writer = self.log = self.ready_in = self.ready_out = None
        try:
            account = pwd.getpwnam(collector_account)
            if account.pw_uid == 0:
                raise ValueError('scheduler output collector must be unprivileged')
            self.log = open_log(bot, root)
            self.saved.append(os.dup(1))
            self.saved.append(os.dup(2))
            self.reader, self.writer = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
            self.ready_in, self.ready_out = os.pipe2(os.O_CLOEXEC)
            # Child output must block normally if the pipe is temporarily full.
            os.set_blocking(self.writer, True)
            self.pid = os.fork()
            if self.pid == 0:
                collector(self.reader, self.writer, self.log, self.ready_out, account)
            os.close(self.reader); self.reader = None
            os.close(self.log); self.log = None
            os.close(self.ready_out); self.ready_out = None
            ready, _, _ = select.select([self.ready_in], [], [], 2)
            if not ready or os.read(self.ready_in, 1) != b'1':
                raise RuntimeError('scheduler output collector did not start')
            os.close(self.ready_in); self.ready_in = None
            os.dup2(self.writer, 1)
            os.dup2(self.writer, 2)
            os.close(self.writer)
            self.writer = None
        except BaseException:
            self.close()
            raise

    def close(self):
        for index, fd in enumerate(self.saved):
            try:
                os.dup2(fd, index + 1)
            finally:
                os.close(fd)
        self.saved = []
        if self.writer is not None:
            os.close(self.writer)
            self.writer = None
        for fd in (self.reader, self.log, self.ready_in, self.ready_out):
            if fd is not None:
                os.close(fd)
        self.reader = self.log = self.ready_in = self.ready_out = None
        if self.pid:
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                try:
                    if os.waitpid(self.pid, os.WNOHANG)[0]:
                        break
                except ChildProcessError:
                    break
                except InterruptedError:
                    continue
                time.sleep(.02)
            self.pid = None


@contextmanager
def capture(bot, root=ROOT, *, collector_account='t4panel-agent'):
    try:
        session = Capture(bot, root, collector_account)
    except (OSError, ValueError, RuntimeError, KeyError):
        yield
        return
    try:
        yield
    finally:
        session.close()
