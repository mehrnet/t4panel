#!/usr/bin/env python3
"""Exercise scheduler handoff checks and owner control decisions."""
import fcntl
import json
import os
from pathlib import Path
import tempfile
import time

import t4panel_scheduler_control as control
import t4panel_scheduler_external as external


BOTS = ("8863203143", "8973044179")


class Roster:
    def __init__(self):
        self.bots = set()
        self.retired = []

    def enabled(self, bot):
        return bot in self.bots

    def set_enabled(self, bot, enabled):
        if enabled:
            self.bots.add(bot)
        else:
            self.bots.discard(bot)
        return sorted(self.bots)

    def revision(self, _bot):
        return "a" * 32

    def retire_revision(self, bot, revision):
        self.retired.append((bot, revision))
        return True


def run():
    test_cgroup_mode()
    test_legacy_unit_states()
    test_external_scheduler_state()
    test_scheduler_lock_validation()
    test_cgroup_observation()
    test_report_revision()
    with tempfile.TemporaryDirectory() as temporary:
        original = control.CONTROL_ROOT
        control.CONTROL_ROOT = Path(temporary)
        control.CONTROL_ROOT.chmod(0o755)
        try:
            test_control_lock()
            test_control_decisions()
        finally:
            control.CONTROL_ROOT = original


def test_cgroup_mode():
    name = "T4PANEL_SCHEDULER_CGROUP"
    previous = os.environ.pop(name, None)
    try:
        assert control.cgroup.enabled()
        os.environ[name] = "0"
        assert not control.cgroup.enabled()
        os.environ[name] = "invalid"
        try:
            control.cgroup.enabled()
        except ValueError:
            pass
        else:
            raise AssertionError("invalid scheduler cgroup mode was accepted")
    finally:
        if previous is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = previous


def test_control_lock():
    with control.control_lock(BOTS[0]):
        with control.control_lock(BOTS[1]):
            pass
        try:
            with control.control_lock(BOTS[0]):
                raise AssertionError("concurrent scheduler control was accepted")
        except RuntimeError as error:
            assert "scheduler control is busy" in str(error)


def test_legacy_unit_states():
    original = control.subprocess.run
    cases = (((0,), True), ((3, 0), True), ((3, 3, 0), True), ((3, 3, 1), False))
    try:
        for return_codes, expected in cases:
            observed = []

            def fake_run(args, **_kwargs):
                observed.append(args[-1])
                index = len(observed) - 1
                return type("Result", (), {"returncode": return_codes[index]})()

            control.subprocess.run = fake_run
            assert control.legacy_cron_active(BOTS[0]) is expected
            expected_units = [f"t4panel-{BOTS[0]}-cron.timer",
                              f"t4panel-{BOTS[0]}-cron.service",
                              f"t4panel-{BOTS[0]}-cron.timer"]
            assert observed == expected_units[:len(return_codes)]
    finally:
        control.subprocess.run = original
    control.subprocess.run = lambda _args, **_kwargs: type(
        "Result", (), {"returncode": 1}
    )()
    try:
        control.legacy_cron_active(BOTS[0])
    except RuntimeError as error:
        assert "cannot verify" in str(error)
    else:
        raise AssertionError("systemd state errors were treated as a stopped legacy cron")
    finally:
        control.subprocess.run = original


def test_scheduler_lock_validation():
    original = control.LOCK_ROOT
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "locks"
        root.mkdir(mode=0o755)
        control.LOCK_ROOT = root
        path = root / f"t4panel-{BOTS[0]}-php.lock"
        try:
            expect_lock_error(BOTS[0], "not provisioned")
            path.touch(mode=0o600)
            path.chmod(0o600)
            assert control.runner_active(BOTS[0], require_present=True) is False
            descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                assert control.runner_active(BOTS[0], require_present=True) is True
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)
            path.chmod(0o644)
            expect_lock_error(BOTS[0], "unsafe tenant PHP lock")
        finally:
            control.LOCK_ROOT = original


def test_external_scheduler_state():
    original = external.subprocess.run
    cases = (
        (0, "LoadState=not-found\nActiveState=inactive\n", True),
        (0, "LoadState=loaded\nActiveState=active\n", False),
        (0, "LoadState=loaded\nActiveState=inactive\n", False),
        (0, "LoadState=not-found\nActiveState=failed\n", False),
        (0, "LoadState=not-found\nLoadState=not-found\nActiveState=inactive\n", False),
        (1, "LoadState=not-found\nActiveState=inactive\n", False),
        (0, "not systemd output\n", False),
    )
    try:
        for code, output, allowed in cases:
            external.subprocess.run = lambda _args, **_kwargs: type(
                "Result", (), {"returncode": code, "stdout": output}
            )()
            try:
                external.require_botsaz_absent()
            except RuntimeError:
                if allowed:
                    raise
            else:
                if not allowed:
                    raise AssertionError("unsafe external scheduler state was accepted")
    finally:
        external.subprocess.run = original


def test_cgroup_observation():
    original_lock, original_cgroup = control.LOCK_ROOT, control.cgroup.ROOT
    with tempfile.TemporaryDirectory(prefix="t4panel-cgroup-state-") as temporary:
        root = Path(temporary)
        control.LOCK_ROOT, control.cgroup.ROOT = root / "locks", root / "groups"
        control.LOCK_ROOT.mkdir(mode=0o755)
        control.cgroup.ROOT.mkdir(mode=0o755)
        lock = control.LOCK_ROOT / f"t4panel-{BOTS[0]}-php.lock"
        lock.touch(mode=0o600)
        lock.chmod(0o600)
        group = control.cgroup.ROOT / f"t4panel-job-{BOTS[0]}"
        group.mkdir(mode=0o755)
        status = group / "cgroup.events"
        try:
            status.write_text("populated 1\nfrozen 0\n")
            assert control.runner_active(BOTS[0], require_present=True)
            assert not control.runner_active(BOTS[1])
            status.write_text("populated 0\nfrozen 0\n")
            assert not control.runner_active(BOTS[0], require_present=True)
            status.write_text("populated 0\npopulated 1\n")
            try:
                control.runner_active(BOTS[0], require_present=True)
            except ValueError:
                pass
            else:
                raise AssertionError("malformed cgroup status was accepted")
        finally:
            control.LOCK_ROOT, control.cgroup.ROOT = original_lock, original_cgroup


def expect_lock_error(bot, message):
    try:
        control.runner_active(bot, require_present=True)
    except ValueError as error:
        assert message in str(error)
    else:
        raise AssertionError(f"scheduler accepted lock state {message}")


def test_report_revision():
    original = control.STATUS_ROOT
    with tempfile.TemporaryDirectory() as temporary:
        control.STATUS_ROOT = Path(temporary)
        path = control.STATUS_ROOT / f"{BOTS[0]}.json"
        path.write_text(json.dumps({"bot": BOTS[0], "enabled": True,
                                    "running": False, "observedAt": int(time.time()),
                                    "rosterRevision": "a" * 32}))
        try:
            assert control.wait_report(BOTS[0], True, timeout=1, revision="a" * 32)
            assert control.wait_report(BOTS[0], True, timeout=0.01, revision="b" * 32) is None
        finally:
            control.STATUS_ROOT = original


def test_control_decisions():
    store = Roster()
    store.set_enabled(BOTS[1], True)
    original = (control.scheduler_running, control.check_bot_ready,
                control.wait_report, control.runner_active, control.legacy_cron_active,
                control.owner_for, control.require_botsaz_absent)
    try:
        def external_blocked():
            raise RuntimeError("Botsaz scheduler requires a coordinated per-bot handoff")

        control.require_botsaz_absent = external_blocked
        expect_enable_rejected(store, BOTS[0], "Botsaz scheduler")
        expect_enable_rejected(store, BOTS[1], "Botsaz scheduler", expected_enabled=True)
        disable_store = Roster()
        disable_store.set_enabled(BOTS[0], True)
        control.scheduler_running = lambda: False
        control.runner_active = lambda _bot, require_present=False: False
        disabled = control.control("disable", BOTS[0], disable_store)
        assert not disabled["enabled"] and disabled["pendingDrain"] and not disabled["applied"]
        control.require_botsaz_absent = lambda: None
        control.scheduler_running = lambda: True
        control.owner_for = lambda _bot, _root: "shared"
        control.check_bot_ready = lambda bot: "8.5" if bot == BOTS[0] else "8.6"
        control.wait_report = lambda _bot, _enabled, **_kwargs: {"enabled": True, "running": False}
        control.owner_for = lambda _bot, _root: None
        expect_enable_rejected(store, BOTS[0], "not assigned")
        control.owner_for = lambda _bot, _root: "transition"
        expect_enable_rejected(store, BOTS[0], "not assigned")
        control.owner_for = lambda _bot, _root: "shared"
        transition_path = control.CONTROL_ROOT / f"webhook-{BOTS[0]}.json"
        transition_path.write_text(json.dumps({'schema': 1, 'botId': BOTS[0], 'action': 'attach',
                                               'phase': 'mutating', 'operationId': 'a' * 32,
                                               'configTag': 'b' * 64}))
        transition_path.chmod(0o600)
        expect_enable_rejected(store, BOTS[0], 'unresolved webhook transition')
        assert store.enabled(BOTS[1]) is True
        transition_path.unlink()
        control.legacy_cron_active = lambda bot: bot == BOTS[0]
        control.runner_active = lambda _bot, require_present=False: False
        expect_enable_rejected(store, BOTS[0], "legacy cron")
        assert store.enabled(BOTS[1]) is True

        control.legacy_cron_active = lambda _bot: False
        control.runner_active = lambda _bot, require_present=False: require_present
        expect_enable_rejected(store, BOTS[0], "lock is busy")
        assert store.enabled(BOTS[1]) is True

        control.runner_active = lambda _bot, require_present=False: not require_present
        enabled = control.control("enable", BOTS[0], store)
        assert enabled == {"botId": BOTS[0], "enabled": True, "pendingDrain": False,
                           "applied": True, "phpVersion": "8.5"}
        observed_revisions = []

        def revision_report(_bot, _enabled, **kwargs):
            observed_revisions.append(kwargs.get("revision"))
            return {"enabled": True, "running": False}

        control.wait_report = revision_report
        assert control.control("enable", BOTS[0], store)["applied"] is True
        assert observed_revisions == ["a" * 32]
        control.legacy_cron_active = lambda bot: bot == BOTS[0]
        expect_enable_rejected(store, BOTS[0], "legacy cron", expected_enabled=True)
        control.legacy_cron_active = lambda _bot: False
        disabled = control.control("disable", BOTS[0], store)
        assert disabled == {"botId": BOTS[0], "enabled": False, "pendingDrain": True,
                            "applied": True}
        assert store.retired == []
        control.runner_active = lambda _bot, require_present=False: False
        control.wait_report = lambda _bot, _enabled, **_kwargs: {"enabled": False, "running": True}
        disabled = control.control("disable", BOTS[0], store)
        assert disabled["pendingDrain"] and not store.retired
        control.wait_report = lambda _bot, _enabled, **_kwargs: {"enabled": False, "running": False}
        disabled = control.control("disable", BOTS[0], store)
        assert disabled["applied"] and not disabled["pendingDrain"]
        assert store.retired == [(BOTS[0], "a" * 32)]

        def missing_lock(_bot, require_present=False):
            if require_present:
                raise ValueError("root-owned scheduler lock is not provisioned")
            return False

        control.runner_active = missing_lock
        try:
            control.control("disable", BOTS[0], store)
        except ValueError as error:
            assert "not provisioned" in str(error)
        else:
            raise AssertionError("scheduler retired a revision without its runner lock")
        assert store.retired == [(BOTS[0], "a" * 32)]

        control.wait_report = lambda _bot, _enabled, **_kwargs: None
        control.runner_active = lambda _bot, require_present=False: not require_present
        expect_enable_rejected(store, BOTS[0], "did not acknowledge")
        assert store.enabled(BOTS[0]) is False
        unavailable = control.control("disable", BOTS[1], store)
        assert unavailable == {"botId": BOTS[1], "enabled": False, "pendingDrain": True,
                              "applied": False}
        control.runner_active = lambda _bot, require_present=False: False
        unavailable = control.control("disable", BOTS[1], store)
        assert unavailable == {"botId": BOTS[1], "enabled": False, "pendingDrain": True,
                               "applied": False}
        try:
            control.control("enable", "7654321098", store)
        except ValueError:
            pass
        else:
            raise AssertionError("scheduler control accepted an unapproved bot")
    finally:
        (control.scheduler_running, control.check_bot_ready,
         control.wait_report, control.runner_active, control.legacy_cron_active,
         control.owner_for, control.require_botsaz_absent) = original


def expect_enable_rejected(store, bot, message, expected_enabled=False):
    try:
        control.control("enable", bot, store)
    except RuntimeError as error:
        assert message in str(error)
    else:
        raise AssertionError(f"shared scheduler enable ignored {message}")
    assert store.enabled(bot) is expected_enabled


if __name__ == "__main__":
    run()
    print("scheduler legacy handoff guards, lock validation and controls passed")
