#!/usr/bin/env python3
"""Test that cron and a PHP switch exclude one another across exec."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

root = Path(__file__).resolve().parent.parent
with tempfile.TemporaryDirectory(prefix="t4panel-cron-lock-") as temp:
    lock = Path(temp) / "lock"
    lock.touch()
    started = Path(temp) / "started"
    version = Path(temp) / "version.env"
    drain = Path(temp) / "draining"
    lifecycle = Path(temp) / "lifecycle"
    lifecycle.mkdir(mode=0o755)
    version.write_text("T4PANEL_PHP_VERSION=8.5\n")
    runner = Path(temp) / "runner.sh"
    source = (root / "deploy/pizza-pilot/run-cron.sh").read_text()
    source = source.replace("/run/lock/t4panel-8863203143-php.lock", str(lock))
    source = source.replace("/run/t4panel-runtime/8863203143/draining", str(drain))
    source = source.replace("/etc/t4panel-pizza-pilot/php-version.env", str(version))
    source = source.replace(
        "/usr/local/libexec/t4panel/check-t4panel-lifecycle.py",
        str(root / "scripts/check-t4panel-lifecycle.py"),
    )
    source = source.replace(
        "/usr/local/libexec/t4panel/check-t4panel-scheduler-owner.py",
        str(root / "scripts/check-t4panel-scheduler-owner.py"),
    )
    source = source[:source.index(". /etc/t4panel-pizza-pilot/php-paths.sh")]
    source += f'printf "%s" "$T4PANEL_PHP_VERSION" > {started}\nexec /bin/sleep 3\n'
    runner.write_text(source)
    with lock.open("r") as switch:
        fcntl.flock(switch, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = subprocess.run(["/bin/sh", str(runner)], capture_output=True, timeout=5)
        assert result.returncode == 0 and not started.exists()
        result = subprocess.run(["/bin/sh", str(runner)], capture_output=True, timeout=5,
                                env=dict(os.environ, T4PANEL_SCHEDULER="1"))
        assert result.returncode == 75 and not started.exists(), "shared scheduler must report a skipped job"
        version.write_text("T4PANEL_PHP_VERSION=8.6\n")
        fcntl.flock(switch, fcntl.LOCK_UN)
    drain.touch()
    result = subprocess.run(["/bin/sh", str(runner)], capture_output=True, timeout=5,
                            env=dict(os.environ, T4PANEL_SCHEDULER="1"))
    assert result.returncode == 75 and not started.exists(), "scheduler runner ignored drain"
    result = subprocess.run(["/bin/sh", str(runner)], capture_output=True, timeout=5)
    assert result.returncode == 0 and not started.exists(), "legacy runner ignored drain"
    drain.unlink()
    state = lifecycle / "8863203143.json"
    state.write_text(json.dumps({"schema": 1, "botId": "8863203143",
                                 "state": "stopped", "updatedAt": 1}) + "\n")
    state.chmod(0o644)
    started.unlink(missing_ok=True)
    env = dict(os.environ, T4PANEL_LIFECYCLE_STATE_ROOT=str(lifecycle), T4PANEL_SCHEDULER="1")
    result = subprocess.run(["/bin/sh", str(runner)], capture_output=True, timeout=5, env=env)
    assert result.returncode == 75 and not started.exists(), "scheduler ignored durable stopped state"
    env.pop("T4PANEL_SCHEDULER")
    result = subprocess.run(["/bin/sh", str(runner)], capture_output=True, timeout=5, env=env)
    assert result.returncode == 0 and not started.exists(), "legacy timer ignored durable stopped state"
    state.write_text("malformed lifecycle state\n")
    result = subprocess.run(["/bin/sh", str(runner)], capture_output=True, timeout=5,
                            env=dict(env, T4PANEL_SCHEDULER="1"))
    assert result.returncode == 74 and not started.exists(), "scheduler did not fail closed on invalid state"
    result = subprocess.run(["/bin/sh", str(runner)], capture_output=True, timeout=5, env=env)
    assert result.returncode == 74 and not started.exists(), "legacy timer did not fail closed on invalid state"
    state.unlink()
    state.symlink_to(lifecycle / "missing-target.json")
    result = subprocess.run(["/bin/sh", str(runner)], capture_output=True, timeout=5, env=env)
    assert result.returncode == 74 and not started.exists(), "cron lifecycle check followed a symlink"
    state.unlink()
    state.write_text(json.dumps({"schema": 1, "botId": "8863203143",
                                 "state": "running", "updatedAt": 2}) + "\n")
    state.chmod(0o644)
    owner = lifecycle / "scheduler-owner-8863203143.json"
    owner.write_text(json.dumps({"schema": 1, "botId": "8863203143", "owner": "shared"}))
    owner.chmod(0o644)
    result = subprocess.run(["/bin/sh", str(runner)], capture_output=True, timeout=5,
                            env=dict(env, T4PANEL_SCHEDULER="1"))
    assert result.returncode == 75 and not started.exists(), "legacy cron ignored shared ownership"
    owner.write_text(json.dumps({"schema": 1, "botId": "8863203143", "owner": "transition"}))
    result = subprocess.run(["/bin/sh", str(runner)], capture_output=True, timeout=5,
                            env=dict(env, T4PANEL_SCHEDULER="1"))
    assert result.returncode == 75 and not started.exists(), "legacy cron ignored handoff fence"
    owner.write_text("malformed ownership state\n")
    result = subprocess.run(["/bin/sh", str(runner)], capture_output=True, timeout=5, env=env)
    assert result.returncode == 74 and not started.exists(), "legacy cron ignored invalid ownership"
    owner.unlink()
    job = subprocess.Popen(["/bin/sh", str(runner)], env=env)
    try:
        for _ in range(100):
            if started.exists():
                break
            time.sleep(.02)
        assert started.exists(), "cron did not start"
        assert started.read_text() == "8.6", "cron did not read the version after acquiring the lock"
        with lock.open("r") as switch:
            try:
                fcntl.flock(switch, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                raise AssertionError("version switch acquired lock during cron")
        assert job.wait(timeout=5) == 0
        with lock.open("r") as switch:
            fcntl.flock(switch, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        if job.poll() is None:
            job.terminate()
            job.wait()
print("cron and version switch lock coordination passed")
