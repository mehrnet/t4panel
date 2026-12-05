#!/usr/bin/env python3
"""Exercise legacy cron detection with disposable systemd units in CI."""
import os
from pathlib import Path
import subprocess
import sys

import t4panel_scheduler_control as control


BOT = "8863203143"
PEER = "8973044179"
BASE = f"t4panel-{BOT}-cron"
UNIT_DIR = Path("/etc/systemd/system")
TIMER = f"{BASE}.timer"
SERVICE = f"{BASE}.service"
EXTERNAL = "botsaz-zone-scheduler.service"
PATHS = (UNIT_DIR / TIMER, UNIT_DIR / SERVICE, UNIT_DIR / EXTERNAL)


def command(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, timeout=15)


def install_units():
    if os.geteuid() != 0 or not Path("/run/systemd/system").is_dir():
        raise RuntimeError("rehearsal requires an isolated root systemd host")
    if any(path.exists() or path.is_symlink() for path in PATHS):
        raise RuntimeError("refusing to overwrite an existing legacy unit")
    PATHS[0].write_text(f"[Timer]\nOnActiveSec=1h\nUnit={SERVICE}\n\n"
                        "[Install]\nWantedBy=timers.target\n")
    PATHS[1].write_text("[Service]\nType=simple\nExecStart=/usr/bin/sleep infinity\n")
    command("systemctl", "daemon-reload")


def expect_state(expected, description):
    actual = control.legacy_cron_active(BOT)
    if actual != expected:
        raise AssertionError(f"{description}: expected {expected}, got {actual}")
    if control.legacy_cron_active(PEER):
        raise AssertionError("legacy unit state leaked into the peer bot")


def exercise_units():
    control.require_botsaz_absent()
    expect_state(False, "installed but inactive")
    command("systemctl", "start", TIMER)
    expect_state(True, "active timer")
    command("systemctl", "stop", TIMER)
    expect_state(False, "stopped timer")
    command("systemctl", "enable", "--runtime", TIMER)
    expect_state(True, "enabled timer")
    command("systemctl", "disable", "--runtime", TIMER)
    command("systemctl", "start", SERVICE)
    expect_state(True, "running legacy cron")
    command("systemctl", "stop", SERVICE)
    expect_state(False, "legacy cron withdrawn")
    PATHS[2].write_text("[Service]\nType=simple\nExecStart=/usr/bin/sleep infinity\n")
    command("systemctl", "daemon-reload")
    expect_external_rejected("installed inactive Botsaz scheduler")
    command("systemctl", "start", EXTERNAL)
    expect_external_rejected("active Botsaz scheduler")
    command("systemctl", "stop", EXTERNAL)
    expect_external_rejected("stopped Botsaz scheduler")


def expect_external_rejected(description):
    try:
        control.require_botsaz_absent()
    except RuntimeError as error:
        if "coordinated per-bot handoff" not in str(error):
            raise
    else:
        raise AssertionError(f"{description} was accepted")


def cleanup():
    for args in (("systemctl", "stop", TIMER, SERVICE, EXTERNAL),
                 ("systemctl", "disable", "--runtime", TIMER)):
        subprocess.run(args, check=False, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=15)
    for path in PATHS:
        path.unlink(missing_ok=True)
    subprocess.run(("systemctl", "daemon-reload"), check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)


def main():
    install_units()
    try:
        exercise_units()
    finally:
        cleanup()
    print("legacy timer and service detection with peer isolation passed")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"legacy scheduler systemd rehearsal: {error}", file=sys.stderr)
        raise SystemExit(1)
