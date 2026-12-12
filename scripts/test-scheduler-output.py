#!/usr/bin/env python3
"""Exercise bounded cron output and peer isolation on a disposable CI runner."""
import os
from pathlib import Path
import pwd
import signal
import subprocess
import sys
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
    with output.capture(FIRST, root, collector_account='nobody'):
        command('fwrite(STDOUT, "first-out\\n"); fwrite(STDERR, "first-err\\n");')
    with output.capture(PEER, root, collector_account='nobody'):
        command('fwrite(STDOUT, "peer-only\\n");')
    first = (root / f"{FIRST}.cron.log").read_bytes()
    peer = (root / f"{PEER}.cron.log").read_bytes()
    assert b"first-out" in first and b"first-err" in first and b"peer-only" not in first
    assert b"peer-only" in peer and b"first-out" not in peer
    assert (root / f"{FIRST}.cron.log").stat().st_mode & 0o777 == 0o640
    denied = subprocess.run(["/usr/sbin/runuser", "-u", "nobody", "--", "/bin/cat",
                             str(root / f"{FIRST}.cron.log")], capture_output=True, timeout=5)
    assert denied.returncode != 0 and not denied.stdout
    with output.capture(FIRST, root, collector_account='nobody'):
        running = subprocess.Popen(["/usr/bin/php", "-r",
                                    'echo "live-marker\\n"; flush(); sleep(3);'])
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            if b"live-marker" in (root / f"{FIRST}.cron.log").read_bytes():
                break
            time.sleep(.1)
        else:
            raise AssertionError("output was not visible during the scheduled run")
        children = Path(f'/proc/{os.getpid()}/task/{os.getpid()}/children').read_text().split()
        statuses = [Path(f'/proc/{pid}/status').read_text() for pid in children]
        nobody = str(pwd.getpwnam('nobody').pw_uid)
        assert any(('Uid:\t' + nobody + '\t' + nobody + '\t' + nobody + '\t' + nobody) in status
                   and 'CapEff:\t0000000000000000' in status for status in statuses)
        assert running.poll() is None and running.wait(timeout=5) == 0
    with output.capture(FIRST, root, collector_account='nobody'):
        command('echo str_repeat("x", 3000000); fwrite(STDERR, "tail-marker\\n");')
    final = (root / f"{FIRST}.cron.log").read_bytes()
    assert len(final) <= output.LIMIT and final.endswith(b"tail-marker\n")
    assert (root / f"{PEER}.cron.log").read_bytes() == peer
    original = output.os.pwrite
    try:
        def broken_write(*_args):
            raise OSError("synthetic full disk")
        output.os.pwrite = broken_write
        with output.capture(FIRST, root, collector_account='nobody'):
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
    with output.capture(FIRST, root, collector_account='nobody'):
        subprocess.run(["/bin/true"], check=True, timeout=5)
    assert outside.read_bytes() == b"untouched"
    try:
        output.open_log("../" + PEER, root)
        raise AssertionError("scheduler accepted an invalid bot")
    except ValueError:
        pass


def check_supervisor_crash(root):
    ready, done = root.parent / 'ready', root.parent / 'done'
    child = ("import os,time; from pathlib import Path; time.sleep(1); "
             "os.write(1,b'after-supervisor-crash\\n'); Path(" + repr(str(done)) + ").write_text('done')")
    parent = ("import subprocess,sys; from pathlib import Path; "
              "sys.path.insert(0," + repr(str(Path(__file__).parent)) + "); "
              "import t4panel_scheduler_output as o\n"
              "with o.capture(" + repr(PEER) + ",Path(" + repr(str(root)) + "),collector_account='nobody'):\n"
              " p=subprocess.Popen([sys.executable,'-c'," + repr(child) + "])\n"
              " Path(" + repr(str(ready)) + ").write_text('ready')\n"
              " p.wait()\n")
    supervisor = subprocess.Popen([sys.executable, '-c', parent], stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 5
        while not ready.exists() and time.monotonic() < deadline:
            if supervisor.poll() is not None:
                raise AssertionError('synthetic supervisor exited before starting')
            time.sleep(.02)
        assert ready.exists()
        os.kill(supervisor.pid, signal.SIGKILL)
        supervisor.wait(timeout=5)
        deadline = time.monotonic() + 6
        log = root / f'{PEER}.cron.log'
        while time.monotonic() < deadline:
            if done.exists() and b'after-supervisor-crash' in log.read_bytes():
                return
            time.sleep(.05)
        raise AssertionError('a surviving cron lost its output after the supervisor crashed')
    finally:
        if supervisor.poll() is None:
            supervisor.kill()
            supervisor.wait(timeout=5)


def main():
    if os.geteuid() != 0 or os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("run this test only as root in an isolated CI runner")
    with tempfile.TemporaryDirectory(prefix="t4panel-scheduler-output-") as name:
        parent = Path(name)
        parent.chmod(0o755)
        root = parent / "logs"
        root.mkdir(mode=0o750)
        check_output(root)
        check_supervisor_crash(root)
        check_unsafe(root)
    print("scheduler output is bounded, isolated, and safely handles unsafe log paths")


if __name__ == "__main__":
    main()
