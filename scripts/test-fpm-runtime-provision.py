#!/usr/bin/env python3
"""Exercise root-owned shared-FPM runtime provisioning in disposable paths."""
import grp
import importlib.util
import os
from pathlib import Path
import pwd
import shutil
import stat
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "t4panel_fpm_runtime_provision", ROOT / "scripts/provision-fpm-runtime.py")
PROVISION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROVISION)
BOT_IDS = ("8863203143", "8973044179")
baseline_users = set()
baseline_groups = set()


def ensure_account(name):
    try:
        pwd.getpwnam(name)
        return
    except KeyError:
        pass
    if subprocess.run(["getent", "group", name], check=False,
                      stdout=subprocess.DEVNULL).returncode:
        subprocess.run(["groupadd", "--system", name], check=True)
    subprocess.run(["useradd", "--system", "--no-create-home", "--home-dir",
                    "/nonexistent", "--shell", "/usr/sbin/nologin", "--gid", name,
                    name], check=True)


def run_as(name, code, *arguments):
    return subprocess.run(["runuser", "-u", name, "--", "python3", "-c", code,
                           *map(str, arguments)], capture_output=True, text=True,
                          check=False)


def expect_rejected(call, label):
    try:
        call()
    except (OSError, ValueError):
        return
    raise AssertionError(f"unsafe provisioning state was accepted: {label}")


def verify(root):
    root.chmod(0o755)
    run_root = root / "run"
    run_root.mkdir(mode=0o755)
    lock_root = root / "locks"
    lock_root.mkdir(mode=0o1777)
    lock_root.chmod(0o1777)
    unsafe_lock_root = root / "unsafe-locks"
    unsafe_lock_root.mkdir(mode=0o777)
    unsafe_lock_root.chmod(0o777)
    expect_rejected(
        lambda: PROVISION.provision(BOT_IDS[0], run_root, unsafe_lock_root),
        "non-sticky writable lock directory",
    )
    first = PROVISION.provision(BOT_IDS[0], run_root, lock_root)
    repeat = PROVISION.provision(BOT_IDS[0], run_root, lock_root)
    PROVISION.provision(BOT_IDS[1], run_root, lock_root)
    assert first["created"]["user"] and first["created"]["group"]
    assert first["created"]["socketDirectory"] and first["created"]["executionLock"]
    assert first["created"]["schedulerLock"]
    assert all(not created for created in repeat["created"].values())
    router_uid = pwd.getpwnam("t4panel-router").pw_uid
    router_gid = grp.getgrnam("t4panel-router").gr_gid
    for bot in BOT_IDS:
        account = pwd.getpwnam("t4b" + bot)
        socket_dir = run_root / ("t4panel-" + bot)
        runtime = run_root / "t4panel-runtime" / bot
        lock = runtime / "execution.lock"
        scheduler_lock = lock_root / f"t4panel-{bot}-php.lock"
        socket_stat, runtime_stat, lock_stat = socket_dir.stat(), runtime.stat(), lock.stat()
        scheduler_stat = scheduler_lock.stat()
        assert (socket_stat.st_uid, socket_stat.st_gid, stat.S_IMODE(socket_stat.st_mode)) == (
            0, router_gid, 0o750)
        assert (runtime_stat.st_uid, runtime_stat.st_gid,
                stat.S_IMODE(runtime_stat.st_mode)) == (0, account.pw_gid, 0o750)
        assert (lock_stat.st_uid, lock_stat.st_gid, stat.S_IMODE(lock_stat.st_mode)) == (
            0, account.pw_gid, 0o640)
        assert (scheduler_stat.st_uid, scheduler_stat.st_gid,
                stat.S_IMODE(scheduler_stat.st_mode)) == (0, 0, 0o600)
        cannot_write_scheduler = run_as(
            "t4b" + bot,
            "import sys; open(sys.argv[1], 'a').write('x')", scheduler_lock)
        assert cannot_write_scheduler.returncode != 0
        can_lock = run_as("t4b" + bot,
                          "import fcntl,sys; f=open(sys.argv[1]); fcntl.flock(f, fcntl.LOCK_SH)",
                          lock)
        assert can_lock.returncode == 0, can_lock.stderr
        can_traverse = run_as("t4panel-router", "import os,sys; os.listdir(sys.argv[1])",
                              socket_dir)
        assert can_traverse.returncode == 0, can_traverse.stderr
        agent_traverse = run_as("t4panel-agent", "import os,sys; os.stat(sys.argv[1])", socket_dir / "web.sock")
        assert "Permission denied" not in agent_traverse.stderr
        assert run_as("t4panel-agent", "import os,sys; os.listdir(sys.argv[1])", socket_dir).returncode != 0
    write_runtime = run_as("t4b" + BOT_IDS[0],
                           "import pathlib,sys; pathlib.Path(sys.argv[1], 'escape').touch()",
                           run_root / "t4panel-runtime" / BOT_IDS[0])
    assert write_runtime.returncode != 0
    peer_read = run_as("t4b" + BOT_IDS[0],
                       "import sys; open(sys.argv[1]).read()",
                       run_root / "t4panel-runtime" / BOT_IDS[1] / "execution.lock")
    assert peer_read.returncode != 0
    expect_rejected(lambda: PROVISION.provision("../8863203143", run_root, lock_root), "bot ID")

    lock_path = run_root / "t4panel-runtime" / BOT_IDS[1] / "execution.lock"
    victim = root / "victim"
    victim.write_text("unchanged")
    lock_path.unlink()
    lock_path.symlink_to(victim)
    expect_rejected(lambda: PROVISION.provision(BOT_IDS[1], run_root, lock_root), "lock symlink")
    assert victim.read_text() == "unchanged"

    link_root = root / "linked-run"
    link_root.mkdir(mode=0o700)
    (link_root / "t4panel-runtime").symlink_to(root, target_is_directory=True)
    expect_rejected(lambda: PROVISION.provision(BOT_IDS[0], link_root, lock_root),
                    "runtime root symlink")
    assert os.stat(run_root / ("t4panel-" + BOT_IDS[0]), follow_symlinks=False).st_uid == 0


def cleanup():
    candidates = ["t4panel-router", "t4panel-agent", *["t4b" + bot for bot in BOT_IDS]]
    for user in candidates:
        if user not in baseline_users and subprocess.run(
                ["getent", "passwd", user], check=False,
                stdout=subprocess.DEVNULL).returncode == 0:
            subprocess.run(["userdel", user], check=False)
    for group in candidates:
        if group not in baseline_groups and subprocess.run(
                ["getent", "group", group], check=False,
                stdout=subprocess.DEVNULL).returncode == 0:
            subprocess.run(["groupdel", group], check=False)


def main():
    if os.geteuid() != 0:
        raise RuntimeError("runtime provision test requires root for disposable identities")
    baseline_users.update(account.pw_name for account in pwd.getpwall())
    baseline_groups.update(group.gr_name for group in grp.getgrall())
    try:
        ensure_account("t4panel-router")
        ensure_account("t4panel-agent")
        with tempfile.TemporaryDirectory(prefix="t4-fpm-provision-") as directory:
            verify(Path(directory))
    finally:
        cleanup()
    print("shared PHP-FPM runtime provisioning is isolated and idempotent")


if __name__ == "__main__":
    main()
