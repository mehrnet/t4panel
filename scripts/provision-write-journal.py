#!/usr/bin/env python3
"""Initialize an empty write journal on a fresh, stopped, isolated zone."""
import fcntl
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys

DIRECTORY = Path("/var/lib/t4panel-agent/write-journal")
MARKER = b"t4panel-write-journal-v1\n"


def require_stopped():
    result = subprocess.run(
        ["/usr/bin/systemctl", "show", "t4panel-agent.service",
         "--property=LoadState", "--property=ActiveState"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
        timeout=5, check=False,
    )
    lines = result.stdout.decode("ascii", "strict").splitlines()
    states = dict(line.split("=", 1) for line in lines if "=" in line)
    if (result.returncode or len(lines) != 2 or set(states) != {"LoadState", "ActiveState"}
            or states["LoadState"] not in ("loaded", "not-found")
            or states["ActiveState"] not in ("inactive", "failed")):
        raise RuntimeError("cannot verify that the t4panel agent is stopped")


def initialize(directory, uid, gid):
    if os.geteuid() != 0 or uid <= 0 or gid <= 0:
        raise PermissionError("journal initialization requires root and an unprivileged agent")
    directory = Path(directory)
    if not directory.is_absolute() or os.path.realpath(directory) != str(directory):
        raise ValueError("unsafe write journal path")
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(descriptor)
        if (info.st_uid != uid or info.st_gid != gid
                or stat.S_IMODE(info.st_mode) != 0o700 or os.listdir(descriptor)):
            raise ValueError("journal must be an empty mode-0700 agent-owned directory")
        create_files(descriptor, uid, gid)
        after = os.stat(directory, follow_symlinks=False)
        if (after.st_dev, after.st_ino) != (info.st_dev, info.st_ino):
            raise RuntimeError("write journal directory changed during initialization")
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def create_files(directory, uid, gid):
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    lock = os.open(".agent.lock", flags, 0o600, dir_fd=directory)
    try:
        os.fchown(lock, uid, gid)
        os.fchmod(lock, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.fsync(lock)
        if os.listdir(directory) != [".agent.lock"]:
            raise RuntimeError("write journal gained content during initialization")
        marker = os.open(".initialized", flags, 0o600, dir_fd=directory)
        try:
            os.fchown(marker, uid, gid)
            os.fchmod(marker, 0o600)
            if os.write(marker, MARKER) != len(MARKER):
                raise OSError("short journal marker write")
            os.fsync(marker)
        finally:
            os.close(marker)
        os.fsync(directory)
    finally:
        os.close(lock)


def main():
    if sys.argv[1:] != ["--fresh-offline-zone"]:
        print("Use --fresh-offline-zone only on a verified fresh isolated zone.", file=sys.stderr)
        return 2
    try:
        require_stopped()
        agent = pwd.getpwnam("t4panel-agent")
        initialize(DIRECTORY, agent.pw_uid, agent.pw_gid)
    except (OSError, ValueError, PermissionError, RuntimeError, KeyError,
            subprocess.TimeoutExpired) as error:
        print(f"Write journal initialization refused: {error}", file=sys.stderr)
        return 1
    print("Fresh write journal initialized. Existing or lost state was not recovered.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
