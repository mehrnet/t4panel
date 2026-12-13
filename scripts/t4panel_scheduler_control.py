#!/usr/bin/env python3
"""Root-owned, bot-scoped enable/disable control for shared cron execution."""
import fcntl
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

from t4panel_scheduler_roster import enrolled_bots, Roster
from t4panel_scheduler_owner import owner_for
from t4panel_scheduler_external import require_botsaz_absent
import t4panel_scheduler_cgroup as cgroup
import t4panel_webhook_journal as webhook_journal


RUNNER = Path("/usr/local/libexec/t4panel/run-cron.py")
LOCK_ROOT = Path("/run/lock")
STATUS_ROOT = Path("/run/t4panel-scheduler")
CONTROL_ROOT = Path("/var/lib/t4panel-lifecycle")


@contextmanager
def control_lock(bot, *, root=None, owner=0):
    root = CONTROL_ROOT if root is None else Path(root)
    info = root.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022
            or os.path.realpath(root) != str(root)):
        raise ValueError("unsafe scheduler control directory")
    path = root / f"scheduler-control-{bot}.lock"
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError("unsafe scheduler control lock")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("scheduler control is busy; retry the request") from error
        yield
    finally:
        os.close(descriptor)


def runner_active(bot, require_present=False):
    parent = LOCK_ROOT.lstat()
    mode = stat.S_IMODE(parent.st_mode)
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0
            or os.path.realpath(LOCK_ROOT) != str(LOCK_ROOT)
            or (mode & 0o022 and not mode & stat.S_ISVTX)):
        raise ValueError("unsafe PHP lock directory")
    path = LOCK_ROOT / f"t4panel-{bot}-php.lock"
    try:
        descriptor = os.open(
            path,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
        )
    except FileNotFoundError:
        if require_present:
            raise ValueError("root-owned scheduler lock is not provisioned")
        return cgroup.active(bot)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError("unsafe tenant PHP lock")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        active = cgroup.active(bot)
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        return active
    finally:
        os.close(descriptor)


def legacy_cron_active(bot):
    timer = f"t4panel-{bot}-cron.timer"
    service = f"t4panel-{bot}-cron.service"
    environment = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"}
    checks = (("is-active", timer), ("is-active", service), ("is-enabled", timer))
    for action, unit in checks:
        result = subprocess.run(
            ["/usr/bin/systemctl", action, "--quiet", unit], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=environment, timeout=5, check=False,
        )
        if result.returncode == 0:
            return True
        inactive_codes = (3, 4) if action == "is-active" else (1, 2, 4)
        if result.returncode not in inactive_codes:
            raise RuntimeError(f"cannot verify legacy cron unit {unit}")
    return False


def scheduler_running():
    return subprocess.run(
        ["/usr/bin/systemctl", "is-active", "--quiet", "t4panel-scheduler.service"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
        timeout=5, check=False,
    ).returncode == 0


def wait_report(bot, enabled, timeout=12, revision=None):
    deadline = time.monotonic() + timeout
    path = STATUS_ROOT / f"{bot}.json"
    while time.monotonic() < deadline:
        try:
            descriptor = os.open(
                path,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
            )
            try:
                info = os.fstat(descriptor)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                        or info.st_nlink != 1 or info.st_size > 4096
                        or info.st_mode & 0o022):
                    raise ValueError("unsafe scheduler status report")
                report = json.loads(os.read(descriptor, 4097))
            finally:
                os.close(descriptor)
            observed = report.get("observedAt")
            if (report.get("bot") == bot and report.get("enabled") is enabled
                    and isinstance(report.get("running"), bool)
                    and isinstance(observed, int) and 0 <= time.time() - observed <= 10
                    and (revision is None or report.get("rosterRevision") == revision)):
                return report
        except FileNotFoundError:
            pass
        time.sleep(0.25)
    return None


def check_bot_ready(bot):
    if bot not in enrolled_bots():
        raise ValueError("scheduler control is limited to the approved test bots")
    if os.geteuid() != 0:
        raise PermissionError("scheduler control must run as root")
    # Import the shared lifecycle validator so the roster cannot re-enable a
    # tenant whose durable state or drain fence says it must remain stopped.
    from t4panel_lifecycle import Manager

    class ReadOnlyReadiness:
        def enabled(self, _bot):
            return True

        def set(self, _action, _bot):
            raise RuntimeError("scheduler control cannot change public routing")

    lifecycle = Manager(ReadOnlyReadiness())
    if lifecycle._read_state(bot) != "running" or lifecycle._marker_exists(bot):
        raise ValueError("bot lifecycle is not running")
    result = subprocess.run(
        [str(RUNNER), "--check", bot], stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
        timeout=10, check=False,
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise ValueError(detail or "bot scheduler runtime is not ready")
    report = json.loads(result.stdout)
    if (not isinstance(report, dict) or report.get("botId") != bot
            or not isinstance(report.get("phpVersion"), str)):
        raise ValueError("invalid scheduler readiness response")
    return report["phpVersion"]


def control(action, bot, roster=None):
    if action not in ("enable", "disable", "status") or bot not in enrolled_bots():
        raise ValueError("invalid scheduler request")
    with control_lock(bot):
        return control_locked(action, bot, roster)


def control_locked(action, bot, roster=None, *, allow_transition=False):
    store = roster or Roster()
    if action == "enable":
        require_botsaz_absent()
        transition = webhook_journal.read(bot, CONTROL_ROOT)
        if transition is not None and transition['phase'] != 'confirmed':
            raise RuntimeError('unresolved webhook transition requires reconciliation')
        owner = owner_for(bot, CONTROL_ROOT)
        if owner != "shared" and not (allow_transition and owner == "transition"):
            raise RuntimeError("bot is not assigned to the shared scheduler")
        if legacy_cron_active(bot):
            raise RuntimeError(
                "legacy cron must be disabled and stopped before shared scheduling"
            )
        if not store.enabled(bot):
            if not scheduler_running():
                raise RuntimeError("shared scheduler service is not active")
            version = check_bot_ready(bot)
            if runner_active(bot, require_present=True):
                raise RuntimeError(
                    "tenant PHP lock is busy; retry after the current cron drains"
                )
            store.set_enabled(bot, True)
            report = wait_report(bot, True, revision=store.revision(bot))
            if report is None:
                store.set_enabled(bot, False)
                raise RuntimeError("shared scheduler did not acknowledge the roster update")
            return {"botId": bot, "enabled": True, "pendingDrain": report["running"],
                    "applied": True, "phpVersion": version}
        # Older enabled roster entries can predate acknowledgement revisions.
        if store.revision(bot) is None:
            store.set_enabled(bot, True)
    if action == "disable":
        store.set_enabled(bot, False)
    enabled = store.enabled(bot)
    revision = store.revision(bot) if action in ("enable", "disable") else None
    can_ack = action == "status" or revision is not None
    report = wait_report(bot, enabled, revision=revision) if can_ack and scheduler_running() else None
    # Without a fresh acknowledgement the scheduler may still hold an older
    # enabled roster, even when the runner lock happens to be idle right now.
    pending = not enabled and (runner_active(bot) or (report is None and action == "disable")
                               or (report is not None and report["running"]))
    if action == "disable" and report is not None and not report["running"] and not pending:
        # A missing lock is not evidence that a surviving runner has drained.
        # Preserve its revision so a later retry can prove the lock is idle.
        if not runner_active(bot, require_present=True):
            store.retire_revision(bot, revision)
    return {"botId": bot, "enabled": enabled, "pendingDrain": pending,
            "applied": report is not None}


def main():
    if os.geteuid() != 0 or len(sys.argv) != 3:
        print("scheduler control requires root, an action and one bot ID", file=sys.stderr)
        return 74
    try:
        print(json.dumps(control(sys.argv[1], sys.argv[2]), separators=(",", ":")))
        return 0
    except Exception as error:
        print(f"t4panel scheduler control: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
