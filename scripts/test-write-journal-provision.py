#!/usr/bin/env python3
"""Exercise first-install journal safeguards with disposable CI directories."""
import importlib.util
import os
from pathlib import Path
import pwd
import stat
import subprocess
import tempfile

SOURCE = Path(__file__).with_name("provision-write-journal.py")
SPEC = importlib.util.spec_from_file_location("provision_write_journal", SOURCE)
provision = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(provision)
ACCOUNT = pwd.getpwnam("nobody")


def refuses(operation):
    try:
        operation()
    except (OSError, ValueError, PermissionError, RuntimeError):
        return
    raise AssertionError("unsafe initialization was accepted")


def directory(parent, name):
    path = parent / name
    path.mkdir(mode=0o700)
    os.chown(path, ACCOUNT.pw_uid, ACCOUNT.pw_gid)
    return path


def test_directories(parent):
    path = directory(parent, "fresh")
    provision.initialize(path, ACCOUNT.pw_uid, ACCOUNT.pw_gid)
    assert (path / ".initialized").read_bytes() == provision.MARKER
    for name in (".agent.lock", ".initialized"):
        info = (path / name).stat()
        assert info.st_uid == ACCOUNT.pw_uid and info.st_gid == ACCOUNT.pw_gid
        assert stat.S_IMODE(info.st_mode) == 0o600
    refuses(lambda: provision.initialize(path, ACCOUNT.pw_uid, ACCOUNT.pw_gid))
    (path / ".initialized").unlink()
    refuses(lambda: provision.initialize(path, ACCOUNT.pw_uid, ACCOUNT.pw_gid))
    assert not (path / ".initialized").exists()
    unsafe = directory(parent, "unsafe")
    unsafe.chmod(0o755)
    refuses(lambda: provision.initialize(unsafe, ACCOUNT.pw_uid, ACCOUNT.pw_gid))
    unsafe.chmod(0o700)
    (unsafe / "old-record.json").write_text("{}")
    refuses(lambda: provision.initialize(unsafe, ACCOUNT.pw_uid, ACCOUNT.pw_gid))
    alias = parent / "alias"
    alias.symlink_to(unsafe, target_is_directory=True)
    refuses(lambda: provision.initialize(alias, ACCOUNT.pw_uid, ACCOUNT.pw_gid))
    refuses(lambda: provision.initialize(unsafe, 0, 0))


def test_concurrent_state_appearing(parent):
    path = directory(parent, "raced")
    original = provision.fcntl.flock
    try:
        def inject(fd, action):
            original(fd, action)
            (path / "prior-record.json").write_text("{}")
        provision.fcntl.flock = inject
        refuses(lambda: provision.initialize(path, ACCOUNT.pw_uid, ACCOUNT.pw_gid))
    finally:
        provision.fcntl.flock = original
    assert not (path / ".initialized").exists()


def test_service_status():
    original = provision.subprocess.run
    try:
        for output, allowed in ((b"LoadState=loaded\nActiveState=inactive\n", True),
                                (b"LoadState=not-found\nActiveState=inactive\n", True),
                                (b"LoadState=loaded\nActiveState=active\n", False),
                                (b"LoadState=error\nActiveState=inactive\n", False),
                                (b"garbled\n", False)):
            provision.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 0, output)
            if allowed:
                provision.require_stopped()
            else:
                refuses(provision.require_stopped)
    finally:
        provision.subprocess.run = original


def main():
    if os.geteuid() != 0 or os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("only run this fixture as root on a disposable GitHub runner")
    with tempfile.TemporaryDirectory(prefix="t4panel-journal-provision-") as temporary:
        test_directories(Path(temporary))
        test_concurrent_state_appearing(Path(temporary))
    test_service_status()
    print("fresh journal initialization and refusal after state loss passed")


if __name__ == "__main__":
    main()
