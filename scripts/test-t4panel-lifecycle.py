#!/usr/bin/env python3
"""Exercise the lifecycle transaction in an isolated temporary filesystem."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from t4panel_scheduler_control import control_lock


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "t4panel_lifecycle", ROOT / "scripts/t4panel_lifecycle.py")
LIFECYCLE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LIFECYCLE)
BOTS = ("8863203143", "8973044179")


class Readiness:
    def __init__(self):
        self.routes = {bot: True for bot in BOTS}
        self.fail = None

    def enabled(self, bot):
        return self.routes[bot]

    def set(self, action, bot):
        if self.fail == (action, bot):
            raise RuntimeError("injected router failure")
        self.routes[bot] = action == "enable"


def fixture(root):
    state, runtime_root, lock_root = (root / "state", root / "runtime", root / "locks")
    for path in (state, runtime_root, lock_root):
        path.mkdir(mode=0o755)
    transactions = root / "transactions"
    transactions.mkdir(mode=0o700)
    gid = os.getegid()
    for bot in BOTS:
        runtime = runtime_root / bot
        runtime.mkdir(mode=0o750)
        os.chown(runtime, os.geteuid(), gid)
        execution = runtime / "execution.lock"
        execution.touch(mode=0o640)
        os.chown(execution, os.geteuid(), gid)
        os.chmod(execution, 0o640)
        scheduler = lock_root / f"t4panel-{bot}-php.lock"
        scheduler.touch(mode=0o600)
        os.chown(scheduler, os.geteuid(), gid)
        os.chmod(scheduler, 0o600)
    readiness = Readiness()
    manager = LIFECYCLE.Manager(
        readiness, state_root=state, runtime_root=runtime_root,
        scheduler_lock_root=lock_root, root_uid=os.geteuid(),
        fpm_transaction_root=transactions,
        group_for_bot=lambda _bot: gid,
    )
    return manager, readiness, runtime_root, lock_root


def verify():
    with tempfile.TemporaryDirectory(prefix="t4-lifecycle-") as directory:
        root = Path(directory)
        manager, readiness, runtime_root, lock_root = fixture(root)
        transition = manager.state_root / f'webhook-{BOTS[0]}.json'
        transition.write_text(json.dumps({'schema': 1, 'botId': BOTS[0], 'action': 'withdraw',
                                          'phase': 'mutating', 'operationId': 'a' * 32,
                                          'configTag': 'b' * 64}))
        transition.chmod(0o600)
        for action in (manager.stop, manager.start):
            try:
                action(BOTS[0], timeout=0)
            except RuntimeError as error:
                assert 'unresolved webhook transition' in str(error)
            else:
                raise AssertionError('standalone lifecycle bypassed an unresolved webhook')
        assert manager.state(BOTS[0])['state'] == 'unknown'
        assert manager.state(BOTS[1])['state'] == 'unknown'
        transition.unlink()
        with control_lock(BOTS[0], root=manager.state_root, owner=os.geteuid()):
            try:
                manager.stop(BOTS[0], timeout=0)
            except RuntimeError as error:
                assert 'busy' in str(error)
            else:
                raise AssertionError('lifecycle raced scheduler control')
            with control_lock(BOTS[1], root=manager.state_root, owner=os.geteuid()):
                assert manager.state(BOTS[1])['state'] == 'unknown'
        stopped = manager.stop(BOTS[0], timeout=0)
        assert stopped["state"] == "stopped" and stopped["publicRoute"] == "disabled"
        assert manager._marker_exists(BOTS[0])
        transaction = manager.fpm_transaction_root / (BOTS[0] + ".json")
        transaction.touch()
        try:
            manager.start(BOTS[0])
        except RuntimeError as error:
            assert "PHP-FPM transaction" in str(error)
        else:
            raise AssertionError("start bypassed an unresolved PHP-FPM transaction")
        assert manager.state(BOTS[0])["state"] == "stopped"
        transaction.unlink()
        assert readiness.enabled(BOTS[1])
        assert manager.state(BOTS[1])["state"] == "unknown"
        original_active = LIFECYCLE.cgroup.active
        LIFECYCLE.cgroup.active = lambda bot: bot == BOTS[0]
        try:
            try:
                with manager._wait_for_drain(BOTS[0], 0):
                    raise AssertionError("active descendants were treated as drained")
            except TimeoutError:
                pass
            with manager._wait_for_drain(BOTS[1], 0):
                pass
        finally:
            LIFECYCLE.cgroup.active = original_active
        started = manager.start(BOTS[0])
        assert started["state"] == "running" and started["publicRoute"] == "enabled"
        assert not manager._marker_exists(BOTS[0])

        manager.stop(BOTS[0], timeout=0)
        readiness.fail = ("enable", BOTS[0])
        try:
            manager.start(BOTS[0])
        except RuntimeError as error:
            assert "injected router failure" in str(error)
        else:
            raise AssertionError("start failure was not propagated")
        assert manager.state(BOTS[0])["state"] == "stopped"
        assert manager.state(BOTS[0])["publicRoute"] == "disabled"
        assert manager._marker_exists(BOTS[0])
        readiness.fail = None
        manager.start(BOTS[0])

        readiness.fail = ("disable", BOTS[0])
        try:
            manager.stop(BOTS[0], timeout=0)
        except RuntimeError as error:
            assert "injected router failure" in str(error)
        else:
            raise AssertionError("router failure was not propagated")
        assert manager.state(BOTS[0])["state"] == "running"
        assert not manager._marker_exists(BOTS[0])
        readiness.fail = None

        scheduler_lock = open(lock_root / f"t4panel-{BOTS[0]}-php.lock", "rb")
        fcntl.flock(scheduler_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            try:
                manager.stop(BOTS[0], timeout=0)
            except TimeoutError as error:
                assert "remains fenced" in str(error)
            else:
                raise AssertionError("busy scheduler lock was not observed")
            try:
                manager.start(BOTS[0], timeout=0)
            except TimeoutError as error:
                assert "remains fenced" in str(error)
            else:
                raise AssertionError("start overlapped the surviving scheduler job")
            assert manager.state(BOTS[0])["state"] == "stopping"
            assert manager.state(BOTS[0])["publicRoute"] == "disabled"
        finally:
            fcntl.flock(scheduler_lock, fcntl.LOCK_UN)
            scheduler_lock.close()
        assert manager.state(BOTS[0])["state"] == "stopping"
        assert manager.state(BOTS[0])["publicRoute"] == "disabled"
        assert manager.stop(BOTS[0], timeout=0)["state"] == "stopped"

        execution_lock = open(runtime_root / BOTS[0] / "execution.lock", "rb")
        fcntl.flock(execution_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            try:
                manager.start(BOTS[0], timeout=0)
            except TimeoutError as error:
                assert "remains fenced" in str(error)
            else:
                raise AssertionError("start overlapped an in-flight PHP request")
            assert manager.state(BOTS[0])["state"] == "stopped"
            assert manager.state(BOTS[0])["publicRoute"] == "disabled"
        finally:
            fcntl.flock(execution_lock, fcntl.LOCK_UN)
            execution_lock.close()
        assert manager.start(BOTS[0])["state"] == "running"

        execution_lock = open(runtime_root / BOTS[0] / "execution.lock", "rb")
        fcntl.flock(execution_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            try:
                manager.stop(BOTS[0], timeout=0)
            except TimeoutError as error:
                assert "remains fenced" in str(error)
            else:
                raise AssertionError("busy PHP execution lock was not observed")
        finally:
            fcntl.flock(execution_lock, fcntl.LOCK_UN)
            execution_lock.close()
        assert manager.state(BOTS[0])["state"] == "stopping"
        assert manager.state(BOTS[0])["publicRoute"] == "disabled"
        assert manager.stop(BOTS[0], timeout=0)["state"] == "stopped"

        state = manager._state_path(BOTS[0])
        manager._write_state(BOTS[1], "starting")
        manager._ensure_marker(BOTS[1])
        readiness.routes[BOTS[1]] = False
        assert manager.start(BOTS[1])["state"] == "running"
        assert manager.state(BOTS[0])["state"] == "stopped"
        state.write_text('{"schema":1,"botId":"8863203143","state":"bad","updatedAt":1}')
        os.chmod(state, 0o644)
        try:
            manager.state(BOTS[0])
        except ValueError:
            pass
        else:
            raise AssertionError("invalid persistent lifecycle state was accepted")
        try:
            manager.stop("1234567890", timeout=0)
        except ValueError:
            pass
        else:
            raise AssertionError("unapproved bot ID was accepted")


if __name__ == "__main__":
    verify()
    print("lifecycle route, durable fence, lock drain, rollback and peer isolation passed")
