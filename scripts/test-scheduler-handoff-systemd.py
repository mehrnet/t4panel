#!/usr/bin/env python3
"""Rehearse the pilot scheduler handoff on a disposable systemd CI host."""
import fcntl
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import t4panel_scheduler_handoff as handoff
import t4panel_scheduler_handoff_journal as journal
from t4panel_scheduler_owner import owner_for
from t4panel_scheduler_roster import Roster


REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("scheduler_fixture", REPO / "scripts/test-shared-scheduler-systemd.py")
fixture = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixture)
LEGACY_ROOT = Path("/etc/t4panel-pizza-pilot")
TIMER_PATH = Path("/etc/systemd/system") / handoff.TIMER
SERVICE = f"t4panel-{handoff.BOT}-cron.service"
SERVICE_PATH = Path("/etc/systemd/system") / SERVICE
BOTSAZ_PATHS = (Path("/var/lib/botsaz-zone"), Path("/run/botsaz-zone"))
FAKE_PHP = Path("/usr/local/libexec/t4panel/fake-legacy-php")


def command(*args):
    return subprocess.run(args, check=True, text=True, capture_output=True, timeout=20)


def install_legacy():
    if any(path.exists() or path.is_symlink()
           for path in (LEGACY_ROOT, TIMER_PATH, SERVICE_PATH, *BOTSAZ_PATHS)):
        raise RuntimeError("refusing to overwrite an existing legacy scheduler fixture")
    fixture.ensure_identity("t4pilot886320")
    command("setfacl", "-m", "u:t4pilot886320:rwx", f"/t4panel/{handoff.BOT}")
    LEGACY_ROOT.mkdir(mode=0o755)
    shutil.copyfile(REPO / "deploy/pizza-pilot/run-cron.sh", handoff.LEGACY_RUNNER)
    handoff.LEGACY_RUNNER.chmod(0o755)
    (LEGACY_ROOT / "php-version.env").write_text("T4PANEL_PHP_VERSION=8.5\n")
    (LEGACY_ROOT / "php-paths.sh").write_text(f"T4PANEL_PHP_CLI={FAKE_PHP}\n")
    FAKE_PHP.write_text(f"#!/bin/sh\nprintf 'start\\n' >> /t4panel/{handoff.BOT}/legacy-starts\n"
                        "exec /usr/bin/sleep 12\n")
    FAKE_PHP.chmod(0o755)
    for path in BOTSAZ_PATHS:
        path.mkdir(mode=0o755)
    shutil.copyfile(REPO / "deploy/pizza-pilot" / SERVICE, SERVICE_PATH)
    shutil.copyfile(REPO / "deploy/pizza-pilot" / handoff.TIMER, TIMER_PATH)
    command("systemctl", "daemon-reload")
    command("systemctl", "enable", "--now", handoff.TIMER)
    command("systemctl", "start", "--no-block", SERVICE)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with handoff.LOCK.open("r") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(handle, fcntl.LOCK_UN)
            except BlockingIOError:
                return
        time.sleep(0.1)
    raise RuntimeError("legacy fixture did not acquire its cron lock")


def expect_busy(callback):
    try:
        callback()
    except RuntimeError as error:
        if not any(text in str(error) for text in ("legacy cron is still active", "cron still holds")):
            raise
    else:
        raise AssertionError("handoff did not wait for the running cron")


def acquire_when_idle(handle):
    deadline = time.monotonic() + 15
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise RuntimeError("shared cron did not become idle")
            time.sleep(0.1)


def exercise():
    # This isolated fixture explicitly controls reloads. Production handoff
    # remains blocked until the manager's loaded state can be attested.
    handoff.verify_legacy_units = lambda: handoff.unit_profile.observe_files(
        handoff.UNIT_ROOT, handoff.TIMER, handoff.SERVICE, handoff.TIMER_SHA256,
        handoff.SERVICE_SHA256, handoff.runner_digest, handoff.systemctl)
    store = Roster()
    store.set_enabled(handoff.BOT, False)
    (handoff.ROOT / f"scheduler-owner-{handoff.BOT}.json").unlink()
    handoff.LOCK.chmod(0o644)
    install_legacy()
    command("systemctl", "start", fixture.UNIT)
    data = handoff.begin(store)
    expect_busy(lambda: handoff.forward(store, data))
    assert owner_for(handoff.BOT) == "transition"
    assert store.enabled("8973044179") and not store.enabled(handoff.BOT)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        result = subprocess.run(["systemctl", "is-active", "--quiet", SERVICE], check=False)
        if result.returncode != 0:
            break
        time.sleep(0.25)
    else:
        raise RuntimeError("legacy fixture did not finish its cron")
    command("systemctl", "daemon-reload")
    command("systemctl", "restart", fixture.UNIT)
    command("systemctl", "start", SERVICE)
    starts = Path(f"/t4panel/{handoff.BOT}/legacy-starts").read_text().splitlines()
    if starts != ["start"]:
        raise RuntimeError("the legacy runner executed while ownership was fenced")
    data = handoff.forward(store, journal.read(handoff.BOT, handoff.ROOT))
    assert data["phase"] == "shared" and owner_for(handoff.BOT) == "shared"
    assert store.enabled(handoff.BOT) and store.enabled("8973044179")
    command("systemctl", "start", SERVICE)
    if Path(f"/t4panel/{handoff.BOT}/legacy-starts").read_text().splitlines() != ["start"]:
        raise RuntimeError("legacy cron ran after shared scheduler ownership")
    with handoff.LOCK.open("r") as running:
        acquire_when_idle(running)
        expect_busy(lambda: handoff.rollback(store, data))
        assert owner_for(handoff.BOT) == "transition"
        fcntl.flock(running, fcntl.LOCK_UN)
    data = handoff.rollback(store, journal.read(handoff.BOT, handoff.ROOT))
    assert data["phase"] == "legacy" and owner_for(handoff.BOT) == "legacy"
    assert not store.enabled(handoff.BOT) and store.enabled("8973044179")
    assert handoff.LOCK.stat().st_mode & 0o777 == 0o644
    assert handoff.timer_state() == (True, True)


def cleanup():
    for args in (("systemctl", "stop", handoff.TIMER, SERVICE),
                 ("systemctl", "disable", handoff.TIMER)):
        subprocess.run(args, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    TIMER_PATH.unlink(missing_ok=True)
    SERVICE_PATH.unlink(missing_ok=True)
    shutil.rmtree(LEGACY_ROOT, ignore_errors=True)
    for path in BOTSAZ_PATHS:
        if path.is_dir():
            path.rmdir()
    subprocess.run(("systemctl", "daemon-reload"), check=False)


def main():
    if len(sys.argv) != 2:
        raise RuntimeError("pass the CI-built agent binary")
    agent = Path(sys.argv[1]).resolve()
    fixture.preflight(agent)
    if any(path.exists() or path.is_symlink()
           for path in (LEGACY_ROOT, TIMER_PATH, SERVICE_PATH, *BOTSAZ_PATHS)):
        raise RuntimeError("legacy fixture paths already exist")
    try:
        fixture.install_fixture(agent)
        exercise()
    except Exception:
        fixture.diagnostics()
        for unit in (handoff.TIMER, SERVICE):
            result = subprocess.run(("systemctl", "status", unit, "--no-pager"),
                                    check=False, capture_output=True, text=True)
            sys.stderr.write(result.stdout + result.stderr)
        result = subprocess.run(("journalctl", "-u", SERVICE, "--no-pager", "-n", "100"),
                                check=False, capture_output=True, text=True)
        sys.stderr.write(result.stdout + result.stderr)
        raise
    finally:
        cleanup()
        fixture.cleanup()
    print("installed systemd scheduler handoff, drain and rollback passed")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"scheduler handoff systemd rehearsal: {error}", file=sys.stderr)
        raise SystemExit(1)
