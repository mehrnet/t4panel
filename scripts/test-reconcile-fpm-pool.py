#!/usr/bin/env python3
"""Rehearse drained per-bot FPM switches and rollback with real FPM in CI."""
import grp
import importlib.util
import os
from pathlib import Path
import pwd
import shutil
import signal
import subprocess
import sys
import tempfile
import t4panel_php_control as PHP_CONTROL
from t4panel_lifecycle import Manager


ROOT = Path(__file__).resolve().parents[1]
BOT_IDS = ("8863203143", "8973044179")
PROVISION_SPEC = importlib.util.spec_from_file_location(
    "t4panel_fpm_reconcile_provision", ROOT / "scripts/provision-fpm-runtime.py")
PROVISION = importlib.util.module_from_spec(PROVISION_SPEC)
PROVISION_SPEC.loader.exec_module(PROVISION)
APPLY_SPEC = importlib.util.spec_from_file_location(
    "t4panel_fpm_reconcile_apply", ROOT / "scripts/apply-fpm-pool.py")
APPLY = importlib.util.module_from_spec(APPLY_SPEC)
APPLY_SPEC.loader.exec_module(APPLY)
RECONCILE_SPEC = importlib.util.spec_from_file_location(
    "t4panel_fpm_reconciler", ROOT / "scripts/reconcile-fpm-pool.py")
RECONCILE = importlib.util.module_from_spec(RECONCILE_SPEC)
RECONCILE_SPEC.loader.exec_module(RECONCILE)
READINESS_SPEC = importlib.util.spec_from_file_location(
    "t4panel_fpm_reconcile_readiness", ROOT / "scripts/public-router-readiness.py")
READINESS = importlib.util.module_from_spec(READINESS_SPEC)
READINESS_SPEC.loader.exec_module(READINESS)
BASELINE_USERS = set()
BASELINE_GROUPS = set()


def ensure_account(name):
    try:
        pwd.getpwnam(name)
        return
    except KeyError:
        pass
    if subprocess.run(["getent", "group", name], check=False,
                      stdout=subprocess.DEVNULL).returncode:
        subprocess.run(["groupadd", "--system", name], check=True)
    subprocess.run(["useradd", "--system", "--no-create-home", "--home-dir",
                    "/nonexistent", "--shell", "/usr/sbin/nologin", "--gid", name,
                    name], check=True)


def php_fpm_binary():
    direct = shutil.which("php-fpm")
    if direct:
        return str(Path(direct).resolve())
    candidates = sorted(Path("/usr/sbin").glob("php-fpm[0-9]*"))
    if not candidates:
        raise RuntimeError("PHP-FPM is not installed in the GitHub Actions environment")
    return str(candidates[-1])


class Masters:
    def __init__(self, config_root, binary):
        self.config_root = config_root
        self.binary = binary
        self.processes = {}

    def sync(self, version, running):
        process = self.processes.get(version)
        active = process is not None and process.poll() is None
        if running and active:
            os.kill(process.pid, signal.SIGUSR2)
            return
        if running:
            process = subprocess.Popen(
                [sys.executable, str(ROOT / "scripts/shared-fpm-master.py"),
                 "serve", version, "--config-root", str(self.config_root),
                 "--binary", self.binary],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, close_fds=True)
            self.processes[version] = process
            return
        if active:
            os.kill(process.pid, signal.SIGQUIT)
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired as error:
                process.kill()
                process.wait(timeout=5)
                raise RuntimeError(f"PHP-FPM {version} did not stop cleanly") from error

    def stop_all(self):
        for version in tuple(self.processes):
            try:
                self.sync(version, False)
            except (ProcessLookupError, RuntimeError):
                process = self.processes[version]
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)


def setup_fixture(root, binary):
    root.chmod(0o755)
    config_root = root / "etc" / "t4panel" / "php-fpm"
    log_root = root / "var" / "log" / "t4panel"
    worktrees = root / "t4panel"
    run_root = root / "run"
    lock_root = root / "locks"
    bootstrap = root / "opt" / "t4panel" / "bootstrap.php"
    for path in (config_root, log_root, worktrees, run_root, lock_root, bootstrap.parent):
        path.mkdir(mode=0o755, parents=True, exist_ok=True)
        path.chmod(0o755)
    shutil.copy2(ROOT / "deploy/runtime/php/bootstrap.php", bootstrap)
    for bot in BOT_IDS:
        PROVISION.provision(bot, run_root, lock_root)
        account = pwd.getpwnam("t4b" + bot)
        worktree = worktrees / bot
        (worktree / "tmp").mkdir(parents=True)
        (worktree / "tmp").chmod(0o700)
        os.chown(worktree, account.pw_uid, account.pw_gid)
        os.chown(worktree / "tmp", account.pw_uid, account.pw_gid)
        marker = run_root / "t4panel-runtime" / bot / "draining"
        descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600)
        os.close(descriptor)
    validator = lambda version, config, executable: APPLY.validate(
        executable, config / version / "fpm.conf")
    masters = Masters(config_root, binary)
    kwargs = {
        "config_root": config_root, "log_root": log_root,
        "worktree_root": worktrees, "run_root": run_root,
        "bootstrap": bootstrap, "binary_for": lambda _version: binary,
        "control": masters.sync, "validator": validator,
    }
    return config_root, log_root, worktrees, run_root, bootstrap, masters, kwargs


def assert_ping(bot, version, run_root):
    RECONCILE._probe(bot, version, run_root, attempts=80)
    READINESS.verify_runtime({"worktreeRoot": str(run_root.parent / "t4panel"),
                              "runRoot": str(run_root)}, bot)
    path = run_root / f"t4panel-{bot}" / "web.sock"
    code = "import socket,sys;s=socket.socket(socket.AF_UNIX);s.connect(sys.argv[1]);s.close()"
    agent = subprocess.run(["runuser", "-u", "t4panel-agent", "-G", "t4panel-router", "--",
                            sys.executable, "-c", code, str(path)], capture_output=True, timeout=5)
    assert agent.returncode == 0, "agent cannot observe the switched PHP socket"


def verify_coordinator(root, config_root, run_root, masters, kwargs):
    state = root / "lifecycle"
    state.mkdir(mode=0o755)
    class Readiness:
        def __init__(self):
            self.routes = {bot: False for bot in BOT_IDS}
        def enabled(self, bot):
            return self.routes[bot]
        def set(self, action, bot):
            self.routes[bot] = action == "enable"
    manager = Manager(Readiness(), state_root=state, runtime_root=run_root / "t4panel-runtime",
                      scheduler_lock_root=root / "locks", fpm_transaction_root=config_root / ".transactions",
                      group_for_bot=lambda bot: grp.getgrnam("t4b" + bot).gr_gid)
    class Adapter:
        def current_version(self, bot):
            return RECONCILE.current_version(bot, config_root)
        def reconcile(self, bot, version):
            return RECONCILE.reconcile(bot, version, **kwargs)
    adapter = Adapter()
    manager.start(BOT_IDS[0])
    result = PHP_CONTROL.change(BOT_IDS[0], "8.2", manager, adapter, check=lambda _v: None)
    assert result["changed"] and manager.state(BOT_IDS[0])["state"] == "running"
    assert_ping(BOT_IDS[0], "8.2", run_root)
    assert_ping(BOT_IDS[1], "8.2", run_root)
    result = PHP_CONTROL.change(BOT_IDS[0], "8.5", manager, adapter, check=lambda _v: None)
    assert result["changed"] and manager.state(BOT_IDS[0])["state"] == "running"
    assert_ping(BOT_IDS[0], "8.5", run_root)
    assert_ping(BOT_IDS[1], "8.2", run_root)


def verify(root, binary):
    (config_root, _log_root, _worktrees, run_root, _bootstrap,
     masters, kwargs) = setup_fixture(root, binary)
    try:
        first = RECONCILE.reconcile(BOT_IDS[0], "8.2", **kwargs)
        assert first["changed"] and first["previousPhpVersion"] is None
        second = RECONCILE.reconcile(BOT_IDS[1], "8.2", **kwargs)
        assert second["changed"]
        assert_ping(BOT_IDS[0], "8.2", run_root)
        assert_ping(BOT_IDS[1], "8.2", run_root)

        moved = RECONCILE.reconcile(BOT_IDS[0], "8.5", **kwargs)
        assert moved["previousPhpVersion"] == "8.2"
        assert_ping(BOT_IDS[0], "8.5", run_root)
        assert_ping(BOT_IDS[1], "8.2", run_root)

        control_failed = False

        def fail_one_target_reload(version, running):
            nonlocal control_failed
            if version == "8.2" and running and not control_failed:
                control_failed = True
                raise RuntimeError("injected target reload failure")
            masters.sync(version, running)

        try:
            RECONCILE.reconcile(BOT_IDS[0], "8.2", **{**kwargs, "control": fail_one_target_reload})
        except RuntimeError as error:
            assert "prior state was restored" in str(error)
        else:
            raise AssertionError("target reload failure did not trigger rollback")
        assert control_failed
        assert_ping(BOT_IDS[0], "8.5", run_root)
        assert_ping(BOT_IDS[1], "8.2", run_root)

        probe_failed = False

        def fail_one_probe(bot, version, runs):
            nonlocal probe_failed
            if bot == BOT_IDS[0] and version == "8.2" and not probe_failed:
                probe_failed = True
                raise RuntimeError("injected FastCGI probe failure")
            RECONCILE._probe(bot, version, runs, attempts=80)

        try:
            RECONCILE.reconcile(BOT_IDS[0], "8.2", **{**kwargs, "probe": fail_one_probe})
        except RuntimeError as error:
            assert "prior state was restored" in str(error)
        else:
            raise AssertionError("failed target health probe did not trigger rollback")
        assert probe_failed
        assert_ping(BOT_IDS[0], "8.5", run_root)
        assert_ping(BOT_IDS[1], "8.2", run_root)

        def simulate_crash(phase):
            if phase == "old-withdrawn":
                raise SystemExit("simulated process interruption")

        try:
            RECONCILE.reconcile(BOT_IDS[0], "8.2",
                                **{**kwargs, "checkpoint": simulate_crash})
        except SystemExit:
            pass
        else:
            raise AssertionError("crash checkpoint did not interrupt the transaction")
        journal = config_root / ".transactions" / f"{BOT_IDS[0]}.json"
        assert journal.is_file(), "interrupted transaction lost its recovery journal"
        recovered = RECONCILE.recover_all(
            config_root, run_root, control=masters.sync,
            binary_for=lambda _version: binary,
            validator=kwargs["validator"])
        assert recovered["recovered"] == [BOT_IDS[0]]
        assert not journal.exists()
        assert_ping(BOT_IDS[0], "8.5", run_root)
        assert_ping(BOT_IDS[1], "8.2", run_root)
        assert RECONCILE.current_version(BOT_IDS[0], config_root) == "8.5"
        assert RECONCILE.current_version(BOT_IDS[1], config_root) == "8.2"

        validation_failed = False

        def fail_target_validation(version, config, executable):
            nonlocal validation_failed
            if version == "8.6" and not validation_failed:
                validation_failed = True
                raise RuntimeError("injected validation failure")
            APPLY.validate(executable, config / version / "fpm.conf")

        try:
            RECONCILE.reconcile(BOT_IDS[0], "8.6",
                                **{**kwargs, "validator": fail_target_validation})
        except RuntimeError as error:
            assert "validation failure" in str(error)
        else:
            raise AssertionError("invalid candidate config was accepted")
        assert validation_failed
        assert RECONCILE.current_version(BOT_IDS[0], config_root) == "8.5"
        assert_ping(BOT_IDS[0], "8.5", run_root)
        assert_ping(BOT_IDS[1], "8.2", run_root)
        verify_coordinator(root, config_root, run_root, masters, kwargs)
    finally:
        masters.stop_all()


def cleanup_identities():
    for user in ("t4panel-router", "t4panel-agent", *["t4b" + bot for bot in BOT_IDS]):
        if user not in BASELINE_USERS and subprocess.run(
                ["getent", "passwd", user], check=False,
                stdout=subprocess.DEVNULL).returncode == 0:
            subprocess.run(["userdel", user], check=False)
    for group in ("t4panel-router", "t4panel-agent", *["t4b" + bot for bot in BOT_IDS]):
        if group not in BASELINE_GROUPS and subprocess.run(
                ["getent", "group", group], check=False,
                stdout=subprocess.DEVNULL).returncode == 0:
            subprocess.run(["groupdel", group], check=False)


def main():
    if os.geteuid() != 0:
        raise RuntimeError("FPM pool reconciliation fixture requires root")
    BASELINE_USERS.update(account.pw_name for account in pwd.getpwall())
    BASELINE_GROUPS.update(group.gr_name for group in grp.getgrall())
    try:
        ensure_account("t4panel-router")
        ensure_account("t4panel-agent")
        with tempfile.TemporaryDirectory(prefix="t4-fpm-reconcile-") as directory:
            verify(Path(directory), php_fpm_binary())
    finally:
        cleanup_identities()
    print("shared FPM pool reconciliation, peer isolation and crash recovery passed")


if __name__ == "__main__":
    main()
