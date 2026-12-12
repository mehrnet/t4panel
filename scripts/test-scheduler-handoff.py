#!/usr/bin/env python3
"""Exercise scheduler handoff interruption and rollback with isolated fixtures."""
import fcntl
import hashlib
import os
from pathlib import Path
import tempfile

import t4panel_scheduler_handoff as handoff
import t4panel_scheduler_handoff_journal as journal
import t4panel_scheduler_owner as ownership


class Store:
    def __init__(self):
        self.bots = {"8973044179"}

    def enabled(self, bot):
        return bot in self.bots


def expect_retry(callback, phrase):
    try:
        callback()
    except RuntimeError as error:
        assert phrase in str(error)
    else:
        raise AssertionError(f"handoff failed to stop for {phrase}")


def run():
    check_candidate_hashes()
    with tempfile.TemporaryDirectory(prefix="t4panel-handoff-") as temporary:
        root = Path(temporary)
        state = root / "state"
        state.mkdir(mode=0o755)
        locks = root / "locks"
        locks.mkdir(mode=0o755)
        lock = locks / "php.lock"
        lock.touch(mode=0o644)
        lock.chmod(0o644)
        run_fixture(state, lock)


def check_candidate_hashes():
    root = Path(__file__).resolve().parent.parent
    cases = (("deploy/pizza-pilot/run-cron.sh", handoff.FENCED_RUNNER_SHA256),
             ("deploy/shared-scheduler/run-cron.py", handoff.SHARED_RUNNER_SHA256),
             ("scripts/t4panel_scheduler_output.py", handoff.OUTPUT_SHA256),
             ("scripts/t4panel_scheduler_cli.py", handoff.CLI_SHA256),
             ("scripts/t4panel_scheduler_external.py", handoff.EXTERNAL_SHA256),
             ("deploy/shared-scheduler/t4panel_scheduler_entrypoint.py", handoff.ENTRYPOINT_SHA256),
             ("scripts/t4panel_scheduler_cgroup.py", handoff.CGROUP_SHA256),
             ("deploy/pizza-pilot/t4panel-8863203143-cron.service", handoff.SERVICE_SHA256),
             ("deploy/pizza-pilot/t4panel-8863203143-cron.timer", handoff.TIMER_SHA256),
             ("scripts/check-t4panel-scheduler-owner.py", handoff.OWNER_GUARD_SHA256),
             ("scripts/t4panel_scheduler_owner.py", handoff.OWNER_LIBRARY_SHA256))
    for path, expected in cases:
        assert hashlib.sha256((root / path).read_bytes()).hexdigest() == expected


def run_fixture(state, lock):
    handoff.ROOT = state
    handoff.LOCK = lock
    handoff.verify_legacy_runner = lambda: None
    handoff.timer_state = lambda: (True, True)
    handoff.control.scheduler_running = lambda: True
    def blocked():
        raise RuntimeError("Botsaz scheduler requires a coordinated per-bot handoff")

    handoff.control.require_botsaz_absent = blocked
    expect_retry(lambda: handoff.begin(Store()), "Botsaz scheduler")
    assert journal.read(handoff.BOT, state) is None
    handoff.control.require_botsaz_absent = lambda: None
    original_active = handoff.control.cgroup.active
    try:
        handoff.control.cgroup.active = lambda _bot: True
        expect_retry(lambda: handoff.change_lock_mode(0o600), "cron descendants")
        assert lock.stat().st_mode & 0o777 == 0o644
    finally:
        handoff.control.cgroup.active = original_active
    handoff.control.check_bot_ready = lambda _bot: "8.5"
    active = {"cron": True, "timer": True, "enabled": True}

    def systemctl(action, _unit):
        if action in ("stop", "start"):
            active["timer"] = action == "start"
        else:
            active["enabled"] = action == "enable"

    def control(action, bot, store, **_kwargs):
        assert ownership.owner_for(bot, state) == "transition"
        if action == "enable":
            store.bots.add(bot)
        else:
            if not store.enabled(bot):
                return {"enabled": False, "applied": False}
            store.bots.discard(bot)
        return {"enabled": store.enabled(bot), "applied": True}

    handoff.systemctl = systemctl
    handoff.control.legacy_cron_active = lambda _bot: active["cron"]
    handoff.control.control_locked = control
    store = Store()
    data = handoff.begin(store)
    handoff.control.require_botsaz_absent = blocked
    expect_retry(lambda: handoff.forward(store, data), "Botsaz scheduler")
    assert ownership.owner_for(handoff.BOT, state) is None
    assert active["timer"] and active["enabled"] and not store.enabled(handoff.BOT)
    handoff.control.require_botsaz_absent = lambda: None
    expect_retry(lambda: handoff.forward(store, data), "legacy cron is still active")
    assert ownership.owner_for(handoff.BOT, state) == "transition"
    assert not active["timer"] and not active["enabled"] and not store.enabled(handoff.BOT)
    active["cron"] = False
    original_write = handoff.write_owner

    def interrupt_shared(bot, owner, root):
        if owner == "shared":
            raise RuntimeError("injected interruption before shared ownership")
        return original_write(bot, owner, root)

    handoff.write_owner = interrupt_shared
    expect_retry(lambda: handoff.forward(store, journal.read(handoff.BOT, state)),
                 "injected interruption")
    assert ownership.owner_for(handoff.BOT, state) == "transition"
    assert store.enabled(handoff.BOT)
    handoff.write_owner = original_write
    data = journal.read(handoff.BOT, state)
    result = handoff.forward(store, data)
    assert result["phase"] == "shared" and store.enabled(handoff.BOT)
    assert ownership.owner_for(handoff.BOT, state) == "shared"
    assert lock.stat().st_mode & 0o777 == 0o600 and store.enabled("8973044179")
    with lock.open("r") as running:
        fcntl.flock(running, fcntl.LOCK_EX | fcntl.LOCK_NB)
        expect_retry(lambda: handoff.rollback(store, result), "cron still holds")
        assert ownership.owner_for(handoff.BOT, state) == "transition"
        assert store.enabled(handoff.BOT)
        fcntl.flock(running, fcntl.LOCK_UN)
    result = handoff.rollback(store, journal.read(handoff.BOT, state))
    assert result["phase"] == "legacy" and not store.enabled(handoff.BOT)
    assert ownership.owner_for(handoff.BOT, state) == "legacy"
    assert lock.stat().st_mode & 0o777 == 0o644 and active["timer"] and active["enabled"]
    assert store.enabled("8973044179")
    active["cron"] = True
    result = handoff.begin(store)
    expect_retry(lambda: handoff.forward(store, result), "legacy cron is still active")
    active["cron"] = False
    result = handoff.rollback(store, journal.read(handoff.BOT, state))
    assert result["phase"] == "legacy" and ownership.owner_for(handoff.BOT, state) == "legacy"
    assert not store.enabled(handoff.BOT) and store.enabled("8973044179")


if __name__ == "__main__":
    run()
    print("scheduler handoff fencing, interruption, draining and rollback passed")
