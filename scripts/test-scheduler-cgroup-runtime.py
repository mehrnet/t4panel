#!/usr/bin/env python3
"""Rehearse an orphaned detached cron under the real shared scheduler unit."""
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import shutil
import sys
import time

import t4panel_scheduler_cgroup as cgroup
import t4panel_scheduler_control as control


REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("scheduler_fixture", REPO / "scripts/test-shared-scheduler-systemd.py")
fixture = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixture)
BOT = "8973044179"
PEER = "8863203143"


def wait_for(predicate, timeout, message):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.2)
    raise RuntimeError(message)


def runner_pid():
    matches = []
    expected = [b"/usr/local/libexec/t4panel/run-cron.py", BOT.encode()]
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = path.read_bytes().rstrip(b"\0").split(b"\0")
            uid = next(line for line in path.with_name('status').read_text().splitlines() if line.startswith('Uid:'))
            if (len(args) == 3 and args[0].endswith(b"python3") and args[1:] == expected
                    and uid.split()[1:3] == ['0', '0']):
                matches.append(int(path.parent.name))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    if len(matches) != 1:
        raise RuntimeError(f"expected one synthetic cron supervisor, found {len(matches)}")
    return matches[0]


def lock_is_free():
    path = Path("/run/lock") / f"t4panel-{BOT}-php.lock"
    with path.open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(lock, fcntl.LOCK_UN)
        return True


def running_report(after):
    path = Path("/run/t4panel-scheduler") / f"{BOT}.json"
    try:
        report = json.loads(path.read_text())
        return report.get("running") is True and report.get("observedAt", 0) > after
    except (FileNotFoundError, json.JSONDecodeError):
        return False


def switch_agent(source):
    target = Path('/opt/t4panel-agent/current/t4panel-agent')
    candidate = target.with_name('.t4panel-agent-next')
    shutil.copyfile(source, candidate)
    candidate.chmod(0o755)
    os.replace(candidate, target)
    fixture.command(['systemctl', 'restart', fixture.UNIT])
    with open(source, 'rb') as expected:
        digest = hashlib.file_digest(expected, 'sha256').digest()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        pid = int(fixture.command(['systemctl', 'show', '-p', 'MainPID', '--value', fixture.UNIT]).stdout)
        try:
            with open(f'/proc/{pid}/exe', 'rb') as running:
                if hashlib.file_digest(running, 'sha256').digest() == digest:
                    return
        except FileNotFoundError:
            pass
        time.sleep(0.1)
    raise RuntimeError('scheduler did not start the expected binary')


def exercise(baseline, candidate=None):
    script = Path("/t4panel") / BOT / "cron/cron.php"
    starts = script.parent / "detached-starts"
    child_ready = script.parent / "detached-ready"
    script.write_text("<?php\nfile_put_contents(__DIR__ . '/detached-starts', \"start\\n\", FILE_APPEND | LOCK_EX);\n"
                      "$child = pcntl_fork();\nif ($child < 0) exit(98);\n"
                      "if ($child === 0) { file_put_contents(__DIR__ . '/detached-ready', 'ready'); "
                      "sleep(90); fwrite(STDOUT, 'surviving-child-output'); exit(0); }\n")
    fixture.command(["systemctl", "start", fixture.UNIT])
    wait_for(lambda: starts.is_file() and child_ready.is_file() and cgroup.active(BOT),
             80, "detached cron did not start")
    output = Path('/var/log/t4panel-scheduler-output') / f'{BOT}.cron.log'
    wait_for(output.is_file, 10, 'cron output collector did not start')
    output_fd = os.open(output, os.O_RDONLY | os.O_CLOEXEC)
    start_minute = int(time.time()) // 60
    pid = runner_pid()
    os.kill(pid, signal.SIGKILL)
    wait_for(lock_is_free, 10, "killed supervisor did not release its lock")
    if not cgroup.active(BOT) or not control.runner_active(BOT, require_present=True):
        raise AssertionError("surviving descendant was treated as drained")
    killed_at = int(time.time())
    wait_for(lambda: running_report(killed_at), 15, "scheduler did not reserve the orphaned job")
    if candidate is None:
        fixture.command(["systemctl", "restart", fixture.UNIT])
    else:
        switch_agent(candidate)
        if not cgroup.active(BOT):
            raise AssertionError("candidate lost the detached child")
        switch_agent(baseline)
        if not cgroup.active(BOT):
            raise AssertionError("rollback lost the detached child")
    restarted_at = int(time.time())
    if not output.is_file() or output.stat().st_ino != os.fstat(output_fd).st_ino:
        raise AssertionError('scheduler restart replaced the persistent cron log')
    wait_for(lambda: running_report(restarted_at), 15, "restart lost the orphaned job")
    peer = Path("/t4panel") / PEER / "cronbot/observed"
    peer_count = len(peer.read_text().splitlines()) if peer.exists() else 0
    wait_for(lambda: int(time.time()) // 60 > start_minute, 70, "next scheduler minute did not arrive")
    wait_for(lambda: peer.exists() and len(peer.read_text().splitlines()) > peer_count,
             75, "peer bot did not continue while the orphan drained")
    if not cgroup.active(BOT) or len(starts.read_text().splitlines()) != 1:
        raise AssertionError("scheduler overlapped or lost the detached child")
    wait_for(lambda: not cgroup.active(BOT), 40, "detached child did not drain")
    try:
        wait_for(lambda: b'surviving-child-output' in os.pread(output_fd, 16384, 0), 5,
                 'surviving cron could not write after its supervisor was killed')
    finally:
        os.close(output_fd)
    if control.runner_active(BOT, require_present=True):
        raise AssertionError("drained child retained scheduler ownership")
    print("orphaned cron remained fenced through scheduler restart; peer continued")


def main():
    if len(sys.argv) not in (2, 3):
        raise RuntimeError("pass the baseline and optional candidate agent binaries")
    agent = Path(sys.argv[1]).resolve()
    candidate = Path(sys.argv[2]).resolve() if len(sys.argv) == 3 else None
    if candidate is not None and (not candidate.is_file() or not os.access(candidate, os.X_OK)):
        raise RuntimeError("CI-built candidate agent binary is missing or not executable")
    fixture.preflight(agent)
    try:
        fixture.install_fixture(agent)
        exercise(agent, candidate)
    except Exception:
        fixture.diagnostics()
        raise
    finally:
        group = cgroup.group_path(BOT)
        kill = group / "cgroup.kill"
        if kill.exists():
            kill.write_text("1")
        fixture.cleanup()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"scheduler cgroup runtime rehearsal: {error}", file=sys.stderr)
        raise SystemExit(1)
