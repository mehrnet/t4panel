#!/usr/bin/env python3
"""Root-only scheduler handoff candidate for the approved Pizza pilot bot."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import t4panel_scheduler_control as control
import t4panel_scheduler_handoff_journal as journal
import t4panel_scheduler_unit_profile as unit_profile
from t4panel_scheduler_owner import owner_for, write_owner
from t4panel_scheduler_roster import Roster


BOT = "8863203143"
ROOT = Path("/var/lib/t4panel-lifecycle")
LOCK = Path(f"/run/lock/t4panel-{BOT}-php.lock")
TIMER = f"t4panel-{BOT}-cron.timer"
SERVICE = f"t4panel-{BOT}-cron.service"
UNIT_ROOT = Path("/etc/systemd/system")
TIMER_SHA256 = "305e8581495c7c24f86392dac7676a76482528173d79605d64d2cb6da532f563"
SERVICE_SHA256 = "02938c52fdaf8fc9941c3e40e6e640a4d717f9a1d75ebb55a22ac54ea5a11f3b"
LEGACY_RUNNER = Path("/etc/t4panel-pizza-pilot/run-cron.sh")
FENCED_RUNNER_SHA256 = "67da10fba2e1296af6b27f590cff6016b15d8734b687cce441491cb1f1d1d9d0"
SHARED_RUNNER_SHA256 = "87dcd63b23fd74767daf1aab879a0d12bd024bb4532a2ba23677c1ea87ddd7a1"
OUTPUT_MODULE = Path("/usr/local/libexec/t4panel/t4panel_scheduler_output.py")
OUTPUT_SHA256 = "19f789ea7bb89d6b85d55d2bea3f367eb5026bc03aac015021ad5a84d3a28b7d"
CLI_MODULE = Path("/usr/local/libexec/t4panel/t4panel_scheduler_cli.py")
CLI_SHA256 = "fa3c53874d421d529b800de6bace0b4af5a42fe3af0b2fc54ba8bb96a8b48efe"
EXTERNAL_MODULE = Path("/usr/local/libexec/t4panel/t4panel_scheduler_external.py")
EXTERNAL_SHA256 = "499616a8237bbe630e3eba19e21bcc89de2167347dda32a8ade0f63605149350"
ENTRYPOINT_MODULE = Path("/usr/local/libexec/t4panel/t4panel_scheduler_entrypoint.py")
ENTRYPOINT_SHA256 = "a50446de95bb6c2665d9f56f4df22beab2fba89537bf92ca6f64ae728e764b59"
CGROUP_MODULE = Path("/usr/local/libexec/t4panel/t4panel_scheduler_cgroup.py")
CGROUP_SHA256 = "77e6cb86fc5dc622e323a55183f3d3ab3a4c3c9cb2e2d6eb8a50ed6f41338255"
OWNER_GUARD = Path("/usr/local/libexec/t4panel/check-t4panel-scheduler-owner.py")
OWNER_LIBRARY = Path("/usr/local/libexec/t4panel/t4panel_scheduler_owner.py")
OWNER_GUARD_SHA256 = "eed3603514959a3f7d9fdfa5bd3e010c7850c657a2196691c3fea2bacb7e24a4"
OWNER_LIBRARY_SHA256 = "23e87ba25ddbee31a5460360703f3ba11a2d5080cf232a9a65c25cede07978b3"


def systemctl(*args):
    result = subprocess.run(["/usr/bin/systemctl", *args], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
                            timeout=15, check=False, text=True)
    if result.returncode:
        raise RuntimeError(f"systemctl {args[0]} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def timer_state():
    text = systemctl("show", TIMER, "--property=LoadState", "--property=ActiveState",
                     "--property=UnitFileState")
    fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    if (fields.get("LoadState") != "loaded" or fields.get("ActiveState") not in ("active", "inactive")
            or fields.get("UnitFileState") not in ("enabled", "disabled")):
        raise RuntimeError("legacy timer state cannot be safely restored")
    return fields["UnitFileState"] == "enabled", fields["ActiveState"] == "active"


def runner_digest(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or info.st_mode & 0o022 or info.st_size > 65536):
            raise ValueError(f"unsafe legacy runner: {path}")
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            return hashlib.sha256(source.read(65537)).hexdigest()
    finally:
        os.close(descriptor)


def verify_legacy_runner():
    verify_legacy_units()
    if runner_digest(LEGACY_RUNNER) != FENCED_RUNNER_SHA256:
        raise RuntimeError("legacy runner does not match the verified ownership-fenced runner")
    if runner_digest(control.RUNNER) != SHARED_RUNNER_SHA256:
        raise RuntimeError("shared runner does not match the verified ownership-fenced runner")
    if runner_digest(OUTPUT_MODULE) != OUTPUT_SHA256:
        raise RuntimeError("scheduler output capture does not match the verified candidate")
    if runner_digest(CLI_MODULE) != CLI_SHA256:
        raise RuntimeError("scheduler CLI configuration does not match the verified candidate")
    if runner_digest(EXTERNAL_MODULE) != EXTERNAL_SHA256:
        raise RuntimeError("external scheduler guard does not match the verified candidate")
    if runner_digest(ENTRYPOINT_MODULE) != ENTRYPOINT_SHA256:
        raise RuntimeError("scheduler entrypoint validator does not match the verified candidate")
    if runner_digest(CGROUP_MODULE) != CGROUP_SHA256:
        raise RuntimeError("scheduler cgroup tracker does not match the verified candidate")
    if (runner_digest(OWNER_GUARD) != OWNER_GUARD_SHA256
            or runner_digest(OWNER_LIBRARY) != OWNER_LIBRARY_SHA256):
        raise RuntimeError("scheduler ownership guard does not match the verified candidate")


def verify_legacy_units():
    unit_profile.verify(UNIT_ROOT, TIMER, SERVICE, TIMER_SHA256, SERVICE_SHA256,
                        runner_digest, systemctl)


def open_php_lock():
    parent = LOCK.parent.lstat()
    mode = stat.S_IMODE(parent.st_mode)
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0
            or (mode & 0o022 and not parent.st_mode & stat.S_ISVTX)):
        raise ValueError("unsafe PHP lock directory")
    descriptor = os.open(LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    info = os.fstat(descriptor)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) not in (0o600, 0o644)):
        os.close(descriptor)
        raise ValueError("unsafe legacy PHP lock")
    return descriptor


def change_lock_mode(mode):
    descriptor = open_php_lock()
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("a cron still holds the PHP lock; retry after it drains") from error
        if control.cgroup.active(BOT):
            raise RuntimeError("cron descendants are still running; retry after they drain")
        os.fchmod(descriptor, mode)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def begin(store):
    control.require_botsaz_absent()
    if owner_for(BOT, ROOT) not in (None, "legacy") or store.enabled(BOT):
        raise RuntimeError("legacy scheduler is not the sole recorded owner")
    if not control.scheduler_running():
        raise RuntimeError("shared scheduler is not active")
    verify_legacy_runner()
    control.check_bot_ready(BOT)
    enabled, active = timer_state()
    descriptor = open_php_lock()
    try:
        lock_mode = stat.S_IMODE(os.fstat(descriptor).st_mode)
    finally:
        os.close(descriptor)
    data = {"schema": 1, "botId": BOT, "phase": "forward", "timerEnabled": enabled,
            "timerActive": active, "lockMode": lock_mode}
    journal.write(BOT, data, ROOT)
    return data


def forward(store, data):
    control.require_botsaz_absent()
    if data["phase"] not in ("forward", "shared"):
        raise RuntimeError("complete or roll back the existing handoff first")
    if data["phase"] == "shared":
        if owner_for(BOT, ROOT) != "shared" or not store.enabled(BOT):
            raise RuntimeError("shared scheduler ownership requires inspection")
        return data
    verify_legacy_runner()
    write_owner(BOT, "transition", ROOT)
    systemctl("stop", TIMER)
    systemctl("disable", TIMER)
    if control.legacy_cron_active(BOT):
        raise RuntimeError("legacy cron is still active; retry after it drains")
    change_lock_mode(0o600)
    result = control.control_locked("enable", BOT, store, allow_transition=True)
    if not result["enabled"] or not result["applied"]:
        raise RuntimeError("shared scheduler has not acknowledged the roster")
    write_owner(BOT, "shared", ROOT)
    data["phase"] = "shared"
    journal.write(BOT, data, ROOT)
    return data


def rollback(store, data):
    if data["phase"] == "legacy":
        return data
    data["phase"] = "rollback"
    journal.write(BOT, data, ROOT)
    write_owner(BOT, "transition", ROOT)
    verify_legacy_runner()
    systemctl("stop", TIMER)
    systemctl("disable", TIMER)
    if control.legacy_cron_active(BOT):
        raise RuntimeError("legacy cron is still active; retry after it drains")
    change_lock_mode(0o600)
    result = control.control_locked("disable", BOT, store)
    if not result["applied"]:
        enabled = control.control_locked("enable", BOT, store, allow_transition=True)
        if not enabled["enabled"] or not enabled["applied"]:
            raise RuntimeError("shared scheduler did not acknowledge the recovery fence")
        result = control.control_locked("disable", BOT, store)
    if not result["applied"]:
        raise RuntimeError("shared scheduler has not acknowledged withdrawal")
    change_lock_mode(data["lockMode"])
    write_owner(BOT, "legacy", ROOT)
    if data["timerEnabled"]:
        systemctl("enable", TIMER)
    if data["timerActive"]:
        systemctl("start", TIMER)
    data["phase"] = "legacy"
    journal.write(BOT, data, ROOT)
    return data


def main():
    if os.geteuid() != 0 or len(sys.argv) != 3 or sys.argv[2] != BOT:
        raise ValueError("expected root, an action and the approved pilot bot ID")
    action = sys.argv[1]
    if action not in ("forward", "rollback", "status"):
        raise ValueError("invalid scheduler handoff action")
    with control.control_lock(BOT):
        store = Roster()
        data = journal.read(BOT, ROOT)
        if action == "status":
            return {"botId": BOT, "journal": data, "owner": owner_for(BOT, ROOT)}
        if action == "forward":
            if data is None or data["phase"] == "legacy":
                data = begin(store)
            return forward(store, data)
        if data is None:
            raise RuntimeError("no scheduler handoff journal exists")
        return rollback(store, data)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), separators=(",", ":")))
    except Exception as error:
        print(f"t4panel scheduler handoff: {error}", file=sys.stderr)
        raise SystemExit(1)
