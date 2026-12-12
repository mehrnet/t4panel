#!/usr/bin/env python3
"""Exercise bounded cron output and peer isolation on a disposable CI runner."""
import os
from pathlib import Path
import subprocess
import tempfile
import time

import t4panel_scheduler_output as output


FIRST = "8863203143"
PEER = "8973044179"


def command(code):
    result = subprocess.run(["/usr/bin/php", "-r", code], stdin=subprocess.DEVNULL,
                            check=False, timeout=20)
    assert result.returncode == 0


def check_output(root):
    with output.capture(FIRST, root):
        command('fwrite(STDOUT, "first-out\\n"); fwrite(STDERR, "first-err\\n");')
    with output.capture(PEER, root):
        command('fwrite(STDOUT, "peer-only\\n");')
    first = (root / f"{FIRST}.cron.log").read_bytes()
    peer = (root / f"{PEER}.cron.log").read_bytes()
    assert b"first-out" in first and b"first-err" in first and b"peer-only" not in first
    assert b"peer-only" in peer and b"first-out" not in peer
    assert (root / f"{FIRST}.cron.log").stat().st_mode & 0o777 == 0o640
    denied = subprocess.run(["/usr/sbin/runuser", "-u", "nobody", "--", "/bin/cat",
                             str(root / f"{FIRST}.cron.log")], capture_output=True, timeout=5)
    assert denied.returncode != 0 and not denied.stdout
    with output.capture(FIRST, root):
        running = subprocess.Popen(["/usr/bin/php", "-r",
                                    'echo "live-marker\\n"; flush(); sleep(3);'])
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            if b"live-marker" in (root / f"{FIRST}.cron.log").read_bytes():
                break
            time.sleep(.1)
        else:
            raise AssertionError("output was not visible during the scheduled run")
        assert running.poll() is None and running.wait(timeout=5) == 0
    with output.capture(FIRST, root):
        command('echo str_repeat("x", 3000000); fwrite(STDERR, "tail-marker\\n");')
    final = (root / f"{FIRST}.cron.log").read_bytes()
    assert len(final) <= output.LIMIT and final.endswith(b"tail-marker\n")
    assert (root / f"{PEER}.cron.log").read_bytes() == peer
    original = output.os.pwrite
    try:
        def broken_write(*_args):
            raise OSError("synthetic full disk")
        output.os.pwrite = broken_write
        with output.capture(FIRST, root):
            command('echo str_repeat("x", 3000000);')
    finally:
        output.os.pwrite = original


def check_unsafe(root):
    outside = root.parent / "outside"
    outside.write_bytes(b"untouched")
    path = root / f"{FIRST}.cron.log"
    path.unlink()
    path.symlink_to(outside)
    try:
        output.open_log(FIRST, root)
        raise AssertionError("scheduler followed a symlink")
    except OSError:
        pass
    with output.capture(FIRST, root):
        subprocess.run(["/bin/true"], check=True, timeout=5)
    assert outside.read_bytes() == b"untouched"
    try:
        output.open_log("../" + PEER, root)
        raise AssertionError("scheduler accepted an invalid bot")
    except ValueError:
        pass


def main():
    if os.geteuid() != 0 or os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("run this test only as root in an isolated CI runner")
    with tempfile.TemporaryDirectory(prefix="t4panel-scheduler-output-") as name:
        parent = Path(name)
        parent.chmod(0o755)
        root = parent / "logs"
        root.mkdir(mode=0o750)
        check_output(root)
        check_unsafe(root)
    print("scheduler output is bounded, isolated, and safely handles unsafe log paths")


if __name__ == "__main__":
    main()
