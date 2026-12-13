#!/usr/bin/env python3
"""Root-owned route and execution lifecycle for the two approved test bots."""
from contextlib import contextmanager
import argparse
import fcntl
import grp
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time
import traceback

from t4panel_scheduler_control import control_lock
import t4panel_scheduler_cgroup as cgroup
import t4panel_webhook_journal as webhook_journal
import t4panel_migration_fence as migration_fence


from t4panel_scheduler_roster import enrolled_bots
BOT_ID = re.compile(r"^[1-9][0-9]{0,19}$")
STATE_ROOT = Path("/var/lib/t4panel-lifecycle")
RUNTIME_ROOT = Path("/run/t4panel-runtime")
SCHEDULER_LOCK_ROOT = Path("/run/lock")
FPM_TRANSACTION_ROOT = Path("/etc/t4panel/php-fpm/.transactions")
STATES = frozenset(("starting", "running", "stopping", "stopped"))


def checked_bot(bot):
    if not isinstance(bot, str) or bot not in enrolled_bots() or not BOT_ID.fullmatch(bot):
        raise ValueError("lifecycle operations are limited to enrolled bots")
    return bot


class Manager:
    def __init__(self, readiness, *, state_root=STATE_ROOT, runtime_root=RUNTIME_ROOT,
                 scheduler_lock_root=SCHEDULER_LOCK_ROOT, fpm_transaction_root=FPM_TRANSACTION_ROOT, root_uid=0,
                 group_for_bot=None, clock=time.time, sleeper=time.sleep):
        self.readiness = readiness
        self.state_root = Path(state_root)
        self.runtime_root = Path(runtime_root)
        self.scheduler_lock_root = Path(scheduler_lock_root)
        self.fpm_transaction_root = Path(fpm_transaction_root)
        self.root_uid = root_uid
        self.group_for_bot = group_for_bot or (lambda bot: grp.getgrnam("t4b" + bot).gr_gid)
        self.clock = clock
        self.sleeper = sleeper

    def _directory(self, path, mode, gid=None):
        path = Path(path)
        path.mkdir(mode=mode, parents=True, exist_ok=True)
        info = path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != self.root_uid
                or (gid is not None and info.st_gid != gid)
                or stat.S_IMODE(info.st_mode) != mode):
            raise ValueError(f"unsafe lifecycle directory: {path}")
        return path

    def _state_path(self, bot):
        self._directory(self.state_root, 0o755)
        return self.state_root / f"{bot}.json"

    def _read_state(self, bot):
        path = self._state_path(bot)
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.root_uid
                or info.st_nlink != 1 or info.st_mode & 0o022 or info.st_size > 4096):
            raise ValueError("unsafe lifecycle state")
        document = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(document, dict)
                or set(document) != {"schema", "botId", "state", "updatedAt"}
                or document["schema"] != 1 or document["botId"] != bot
                or document["state"] not in STATES
                or not isinstance(document["updatedAt"], int)):
            raise ValueError("invalid lifecycle state")
        return document["state"]

    def _write_state(self, bot, state):
        if state not in STATES:
            raise ValueError("invalid lifecycle state")
        path = self._state_path(bot)
        document = {"schema": 1, "botId": bot, "state": state,
                    "updatedAt": int(self.clock())}
        content = (json.dumps(document, separators=(",", ":")) + "\n").encode()
        descriptor, temporary = tempfile.mkstemp(prefix=f".{bot}.", dir=path.parent)
        try:
            os.fchmod(descriptor, 0o644)
            os.fchown(descriptor, self.root_uid, 0 if self.root_uid == 0 else os.getegid())
            with os.fdopen(descriptor, "wb") as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    def _runtime_directory(self, bot):
        gid = self.group_for_bot(bot)
        parent = self.runtime_root.lstat()
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != self.root_uid
                or parent.st_mode & 0o022):
            raise ValueError("unsafe bot runtime root")
        path = self.runtime_root / bot
        info = path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != self.root_uid
                or info.st_gid != gid or stat.S_IMODE(info.st_mode) != 0o750):
            raise ValueError("unsafe bot runtime directory")
        return path, gid

    def _marker(self, bot):
        directory, _ = self._runtime_directory(bot)
        return directory / "draining"

    def _marker_exists(self, bot):
        marker = self._marker(bot)
        try:
            info = marker.lstat()
        except FileNotFoundError:
            return False
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.root_uid
                or info.st_nlink != 1 or info.st_mode & 0o022):
            raise ValueError("unsafe bot drain marker")
        return True

    def _ensure_marker(self, bot):
        if self._marker_exists(bot):
            return
        marker = self._marker(bot)
        descriptor, temporary = tempfile.mkstemp(prefix=".draining.", dir=marker.parent)
        try:
            os.fchmod(descriptor, 0o644)
            os.fchown(descriptor, self.root_uid, self.group_for_bot(bot))
            with os.fdopen(descriptor, "wb") as output:
                output.write(json.dumps({"schema": 1, "botId": bot}).encode() + b"\n")
                output.flush()
                os.fsync(output.fileno())
            try:
                os.link(temporary, marker, follow_symlinks=False)
            except FileExistsError:
                self._marker_exists(bot)
            directory = os.open(marker.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    def _remove_marker(self, bot):
        if self._marker_exists(bot):
            marker = self._marker(bot)
            marker.unlink()
            directory = os.open(marker.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)

    def _operation_lock(self, bot, *, blocking=True):
        path = self._state_path(bot).with_suffix(".lock")
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.root_uid
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
            os.close(fd)
            raise ValueError("unsafe lifecycle operation lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BaseException:
            os.close(fd)
            raise
        return fd

    @contextmanager
    def _wait_for_drain(self, bot, timeout):
        runtime, gid = self._runtime_directory(bot)
        scheduler_parent = self.scheduler_lock_root.lstat()
        parent_mode = scheduler_parent.st_mode & 0o7777
        if (not stat.S_ISDIR(scheduler_parent.st_mode)
                or scheduler_parent.st_uid != self.root_uid
                or (parent_mode & 0o022 != 0 and parent_mode & stat.S_ISVTX == 0)):
            raise ValueError("unsafe scheduler lock directory")
        locks = ((self.scheduler_lock_root / f"t4panel-{bot}-php.lock", None),
                 (runtime / "execution.lock", gid))
        deadline = time.monotonic() + timeout
        held = []
        try:
            for path, expected_gid in locks:
                fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
                info = os.fstat(fd)
                valid = (stat.S_ISREG(info.st_mode) and info.st_uid == self.root_uid
                         and info.st_nlink == 1 and not info.st_mode & 0o022)
                if expected_gid is not None:
                    valid = valid and info.st_gid == expected_gid and stat.S_IMODE(info.st_mode) == 0o640
                if not valid:
                    os.close(fd)
                    raise ValueError(f"unsafe runtime lock: {path}")
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        held.append(fd)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            os.close(fd)
                            raise TimeoutError("bot work is still draining")
                        self.sleeper(0.05)
            while cgroup.active(bot):
                if time.monotonic() >= deadline:
                    raise TimeoutError("bot cron descendants are still draining")
                self.sleeper(0.05)
            yield tuple(held)
        finally:
            for fd in reversed(held):
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)

    def state(self, bot):
        checked_bot(bot)
        return {"botId": bot, "state": self._read_state(bot) or "unknown",
                "draining": self._marker_exists(bot),
                "publicRoute": "enabled" if self.readiness.enabled(bot) else "disabled"}

    def stop(self, bot, timeout=30):
        checked_bot(bot)
        if not isinstance(timeout, (int, float)) or timeout < 0 or timeout > 300:
            raise ValueError("drain timeout must be between zero and 300 seconds")
        self._state_path(bot)
        with control_lock(bot, root=self.state_root, owner=self.root_uid):
            operation = self._operation_lock(bot)
            try:
                self._check_webhook_transition(bot)
                return self._stop_locked(bot, timeout)
            finally:
                os.close(operation)

    def _stop_locked(self, bot, timeout):
        previous = self._read_state(bot)
        marker_existed = self._marker_exists(bot)
        self._write_state(bot, "stopping")
        self._ensure_marker(bot)
        try:
            self.readiness.set("disable", bot)
        except Exception:
            if previous in (None, "running") and not marker_existed:
                try:
                    if self.readiness.enabled(bot):
                        self._remove_marker(bot)
                        self._write_state(bot, "running")
                except Exception:
                    pass
            raise
        try:
            with self._wait_for_drain(bot, timeout):
                self._write_state(bot, "stopped")
        except TimeoutError as error:
            raise TimeoutError("route is withdrawn; bot remains fenced while work drains") from error
        return self.state(bot)

    def start(self, bot, timeout=30):
        checked_bot(bot)
        if not isinstance(timeout, (int, float)) or timeout < 0 or timeout > 300:
            raise ValueError("drain timeout must be between zero and 300 seconds")
        self._state_path(bot)
        with control_lock(bot, root=self.state_root, owner=self.root_uid):
            operation = self._operation_lock(bot)
            try:
                self._check_webhook_transition(bot)
                return self._start_locked(bot, timeout)
            finally:
                os.close(operation)

    def _check_webhook_transition(self, bot):
        transition = webhook_journal.read(bot, self.state_root, owner=self.root_uid)
        if transition is not None and transition['phase'] != 'confirmed':
            raise RuntimeError('unresolved webhook transition requires reconciliation')

    def _check_fpm_transaction(self, bot):
        try:
            (self.fpm_transaction_root / f"{bot}.json").lstat()
        except FileNotFoundError:
            return
        raise RuntimeError("unresolved PHP-FPM transaction requires recovery")

    def _start_with_webhook_locked(self, bot, timeout, attach):
        """Keep PHP and cron fenced until webhook attachment is confirmed."""
        migration_fence.assert_unfenced(self, bot)
        self._check_fpm_transaction(bot)
        self._write_state(bot, "starting")
        self._ensure_marker(bot)
        try:
            with self._wait_for_drain(bot, timeout):
                self.readiness.set("enable", bot)
                observed = attach()
                if not isinstance(observed, dict) or observed.get("phase") != "confirmed":
                    raise RuntimeError("webhook transition is not confirmed")
                self._write_state(bot, "running")
                self._remove_marker(bot)
        except TimeoutError as error:
            raise TimeoutError("bot remains fenced while work drains") from error
        return self.state(bot)

    def _start_locked(self, bot, timeout):
        migration_fence.assert_unfenced(self, bot)
        self._check_fpm_transaction(bot)
        previous = self._read_state(bot)
        marker_existed = self._marker_exists(bot)
        route_enabled = self.readiness.enabled(bot)
        if previous == "running" and not marker_existed and route_enabled:
            return self.state(bot)
        if previous is None and not marker_existed and route_enabled:
            self.readiness.set("enable", bot)
            self._write_state(bot, "running")
            return self.state(bot)
        self._ensure_marker(bot)
        try:
            with self._wait_for_drain(bot, timeout):
                self._write_state(bot, "starting")
                self.readiness.set("enable", bot)
                self._write_state(bot, "running")
                self._remove_marker(bot)
        except TimeoutError as error:
            raise TimeoutError("bot remains fenced while work drains") from error
        except Exception as failure:
            self._ensure_marker(bot)
            try:
                self.readiness.set("disable", bot)
                self._write_state(bot, "stopped")
            except Exception as rollback:
                raise RuntimeError(
                    f"start failed ({failure}); route rollback failed ({rollback}); bot remains fenced"
                ) from failure
            raise
        return self.state(bot)


class Readiness:
    def __init__(self, module, config):
        self.module = module
        self.config = config

    def enabled(self, bot):
        return self.module.applied_state(self.config, bot)

    def set(self, action, bot):
        self.module.set_readiness(action, bot, self.config)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop", "status"))
    parser.add_argument("bot_id")
    parser.add_argument("--drain-timeout", type=float, default=30)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("lifecycle operations must run as root")
    try:
        checked_bot(args.bot_id)
        readiness_path = Path(__file__).with_name("public-router-readiness.py")
        spec = importlib.util.spec_from_file_location("t4panel_lifecycle_readiness", readiness_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        config = module.load_inventory().checked_config(module.CONFIG)
        manager = Manager(Readiness(module, config))
        if args.action == "stop":
            result = manager.stop(args.bot_id, args.drain_timeout)
        elif args.action == "start":
            result = manager.start(args.bot_id, args.drain_timeout)
        else:
            result = manager.state(args.bot_id)
        print(json.dumps(result, separators=(",", ":")))
    except Exception as error:
        print(f"t4panel lifecycle: {error}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
