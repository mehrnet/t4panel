#!/usr/bin/env python3
"""Capture a bounded, private tail of a tracked scheduler job's output."""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import select
import stat
import threading
import time


ROOT = Path("/run/t4panel-scheduler")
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


def drain(reader, log, stop):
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
        while not stop.is_set():
            ready, _, _ = select.select([reader], [], [], 0.2)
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


class Capture:
    def __init__(self, bot, root):
        self.saved = []
        self.stop = threading.Event()
        self.thread = None
        self.reader = self.writer = self.log = None
        try:
            self.log = open_log(bot, root)
            self.saved.append(os.dup(1))
            self.saved.append(os.dup(2))
            self.reader, self.writer = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
            # Child output must block normally if the pipe is temporarily full.
            os.set_blocking(self.writer, True)
            self.thread = threading.Thread(target=drain, args=(self.reader, self.log, self.stop), daemon=True)
            self.thread.start()
            self.reader = self.log = None  # The reader thread owns these descriptors.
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
        if self.thread is not None:
            self.thread.join(2)
            if self.thread.is_alive():
                self.stop.set()
                self.thread.join(0.5)
        for fd in (self.reader, self.log):
            if fd is not None:
                os.close(fd)
        self.reader = self.log = None


@contextmanager
def capture(bot, root=ROOT):
    try:
        session = Capture(bot, root)
    except (OSError, ValueError, RuntimeError):
        yield
        return
    try:
        yield
    finally:
        session.close()
