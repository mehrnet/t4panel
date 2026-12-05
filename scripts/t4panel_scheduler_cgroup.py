#!/usr/bin/env python3
"""Track one shared-scheduler job's descendants in a delegated cgroup v2."""
import os
from pathlib import Path
import re
import stat
import subprocess
import time


ROOT = Path("/sys/fs/cgroup/system.slice/t4panel-scheduler.service")
SELF = "0::/system.slice/t4panel-scheduler.service"
BOT = re.compile(r"[1-9][0-9]{0,19}\Z", re.ASCII)


def enabled():
    value = os.environ.get("T4PANEL_SCHEDULER_CGROUP", "0")
    if value not in ("0", "1"):
        raise ValueError("invalid scheduler cgroup mode")
    return value == "1"


def _directory(path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
            or os.path.realpath(path) != str(path)):
        raise ValueError("unsafe scheduler cgroup directory")


def group_path(bot):
    if not isinstance(bot, str) or BOT.fullmatch(bot) is None:
        raise ValueError("invalid scheduler bot ID")
    return ROOT / ("t4panel-job-" + bot)


def populated(group):
    _directory(group)
    descriptor = os.open(group / "cgroup.events", os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        raw = os.read(descriptor, 4097)
    finally:
        os.close(descriptor)
    if len(raw) > 4096:
        raise ValueError("scheduler cgroup status is too large")
    values = [line.split() for line in raw.decode("ascii").splitlines()]
    matches = [line[1] for line in values if len(line) == 2 and line[0] == "populated"]
    if len(matches) != 1 or matches[0] not in ("0", "1"):
        raise ValueError("invalid scheduler cgroup status")
    return matches[0] == "1"


def active(bot):
    group = group_path(bot)
    try:
        _directory(ROOT)
    except FileNotFoundError:
        return False
    try:
        _directory(group)
    except FileNotFoundError:
        return False
    return populated(group)


def prepare(bot):
    if SELF not in Path("/proc/self/cgroup").read_text().splitlines():
        raise ValueError("scheduler runner is outside its delegated service cgroup")
    _directory(ROOT)
    if not (ROOT / "cgroup.controllers").is_file():
        raise ValueError("scheduler cgroup v2 delegation is unavailable")
    group = group_path(bot)
    try:
        group.mkdir(mode=0o755)
    except FileExistsError:
        pass
    return None if populated(group) else group


def execute(command, group, *, cwd):
    # Join before fork so even a supervisor crash during spawn leaves every
    # child in the job group. The scheduler lock is held throughout.
    (group / "cgroup.procs").write_text(str(os.getpid()))
    try:
        process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, close_fds=True)
        status = process.wait()
    finally:
        # Move the supervisor back before waiting for an empty child group.
        # If this fails, exiting leaves surviving children visible to recovery.
        (ROOT / "cgroup.procs").write_text(str(os.getpid()))
    while populated(group):
        time.sleep(0.1)
    return status


def retire(group):
    if group is not None and not populated(group):
        group.rmdir()
