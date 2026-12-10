#!/usr/bin/env python3
"""Validate isolated bot pools with the runner's real PHP-FPM parser."""
import importlib.util
import os
from pathlib import Path
import pwd
import shutil
import stat
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "t4panel_fpm_pool", ROOT / "scripts/render-fpm-pool.py")
POOL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(POOL)
APPLY_SPEC = importlib.util.spec_from_file_location(
    "t4panel_apply_fpm_pool", ROOT / "scripts/apply-fpm-pool.py")
APPLY = importlib.util.module_from_spec(APPLY_SPEC)
APPLY_SPEC.loader.exec_module(APPLY)
MASTER_SCRIPT = ROOT / "scripts/shared-fpm-master.py"
MASTER_TEST_SPEC = importlib.util.spec_from_file_location(
    "t4panel_shared_fpm_master_test", ROOT / "scripts/test-shared-fpm-master.py")
MASTER_TEST = importlib.util.module_from_spec(MASTER_TEST_SPEC)
MASTER_TEST_SPEC.loader.exec_module(MASTER_TEST)
BOT_IDS = ("8863203143", "8973044179")
created_users = []
created_groups = []


def ensure_account(name):
    try:
        pwd.getpwnam(name)
        return
    except KeyError:
        pass
    if subprocess.run(["getent", "group", name], check=False,
                      stdout=subprocess.DEVNULL).returncode:
        subprocess.run(["groupadd", "--system", name], check=True)
        created_groups.append(name)
    subprocess.run(["useradd", "--system", "--no-create-home", "--shell",
                    "/usr/sbin/nologin", "--gid", name, name], check=True)
    created_users.append(name)


def fpm_binary():
    direct = shutil.which("php-fpm")
    if direct:
        return direct
    candidates = sorted(Path("/usr/sbin").glob("php-fpm[0-9]*"))
    if not candidates:
        raise RuntimeError("PHP-FPM is not installed in the CI environment")
    return str(candidates[-1])


def parse_master(binary, config, pools):
    config.write_text(
        "[global]\ndaemonize = no\nerror_log = stderr\ninclude = "
        + str(pools / "*.conf") + "\n"
    )
    result = subprocess.run([binary, "-t", "-y", str(config)],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        raise AssertionError(result.stdout + result.stderr)


def render_bot_pool(bot, version, roots, pools):
    worktrees, runs, logs, runtime_root, bootstrap = roots
    ensure_account("t4b" + bot)
    tree = worktrees / bot
    (tree / "tmp").mkdir(parents=True, exist_ok=True)
    (runs / ("t4panel-" + bot)).mkdir(parents=True, exist_ok=True)
    (logs / bot).mkdir(parents=True, exist_ok=True)
    runtime = runtime_root / bot
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "execution.lock").touch()
    rendered = POOL.render(bot, version, str(worktrees), str(runs), str(logs),
                           str(runtime_root), str(bootstrap))
    (pools / (bot + ".conf")).write_text(rendered)
    assert f"listen = {runs}/t4panel-{bot}/web.sock" in rendered
    assert f"user = t4b{bot}" in rendered
    assert f"env[T4PANEL_BOT_ID] = {bot}" in rendered
    assert f"env[T4PANEL_RUNTIME_DIR] = {runtime_root}/{bot}" in rendered
    assert "clear_env = yes" in rendered
    assert "auto_prepend_file] = " + str(bootstrap) in rendered
    assert "request_terminate_timeout" not in rendered


def validate_pools(binary, root):
    root.chmod(0o755)
    worktrees, runs, logs = (root / name for name in ("worktrees", "run", "logs"))
    runtime_root, bootstrap = root / "runtime", root / "bootstrap.php"
    shutil.copy2(ROOT / "deploy/runtime/php/bootstrap.php", bootstrap)
    pool_root = root / "pools"
    pool_root.mkdir()
    roots = worktrees, runs, logs, runtime_root, bootstrap
    shared_version = pool_root / "8.2"
    shared_version.mkdir()
    for bot in BOT_IDS:
        render_bot_pool(bot, "8.2", roots, shared_version)
        assert "ping.path = /_t4panel-ping" in (shared_version / f"{bot}.conf").read_text()
        assert f"ping.response = t4panel-pong-{bot}-php-8.2" in (
            shared_version / f"{bot}.conf").read_text()
    ensure_account("t4panel-router")
    ensure_account("t4panel-agent")
    parse_master(binary, root / "fpm-8.2.conf", shared_version)
    verify_shared_master_unit()
    alternate_version = pool_root / "8.5"
    alternate_version.mkdir()
    render_bot_pool(BOT_IDS[1], "8.5", roots, alternate_version)
    parse_master(binary, root / "fpm-8.5.conf", alternate_version)
    config_root = validate_root_apply(binary, root, roots)
    validate_shared_master(binary, root, config_root)


def verify_shared_master_unit():
    agent_dropin = (ROOT / "deploy/t4panel-agent-shared-php.conf.example").read_text()
    assert "SupplementaryGroups=t4panel-router\n" in agent_dropin
    unit = Path("/etc/systemd/system/t4panel-php-fpm@8.2.service")
    helper_directory = Path("/usr/local/libexec/t4panel")
    helper = helper_directory / "shared-fpm-master.py"
    if unit.exists() or helper_directory.exists():
        raise RuntimeError("refusing to replace an existing t4panel FPM service fixture")
    helper_directory.mkdir(parents=True)
    shutil.copy2(MASTER_SCRIPT, helper)
    helper.chmod(0o755)
    shutil.copy2(ROOT / "deploy/t4panel-php-fpm@.service", unit)
    unit.chmod(0o644)
    try:
        result = subprocess.run(["systemd-analyze", "verify", str(unit)],
                                capture_output=True, text=True, check=False)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
    finally:
        unit.unlink(missing_ok=True)
        helper.unlink(missing_ok=True)
        helper_directory.rmdir()


def validate_root_apply(binary, root, roots):
    config_root = root / "managed-pools"
    logs = root / "managed-logs"
    worktrees, runs, _, runtime_root, bootstrap = roots
    stage = lambda bot, version: APPLY.apply(
        bot, version, config_root, binary, logs, worktrees, runs,
        runtime_root, bootstrap)
    first = stage(BOT_IDS[0], "8.2")
    assert first == {"botId": BOT_IDS[0], "phpVersion": "8.2",
                     "changed": True, "active": False}
    error_log = logs / BOT_IDS[0] / "php-error.log"
    error_log.write_text("synthetic PHP error")
    assert subprocess.run(["runuser", "-u", "t4panel-agent", "--", "cat", str(error_log)],
                          capture_output=True, text=True, check=True).stdout == "synthetic PHP error"
    assert subprocess.run(["runuser", "-u", "t4panel-agent", "--", "cat", str(logs / BOT_IDS[0] / "access.log")],
                          capture_output=True).returncode != 0
    pool = config_root / "8.2" / "pools" / (BOT_IDS[0] + ".conf")
    original = pool.read_bytes()
    assert stage(BOT_IDS[0], "8.2")["changed"] is False
    bad_pool = config_root / "8.2" / "pools" / "invalid.conf"
    bad_pool.write_text("[invalid]\nunknown_directive = yes\n")
    try:
        stage(BOT_IDS[1], "8.2")
    except RuntimeError:
        pass
    else:
        raise AssertionError("invalid shared FPM master was accepted")
    assert not (config_root / "8.2" / "pools" / (BOT_IDS[1] + ".conf")).exists()
    pool.write_bytes(original + b"; force a managed replacement\n")
    pool.chmod(0o640)
    modified = pool.read_bytes()
    try:
        stage(BOT_IDS[0], "8.2")
    except RuntimeError:
        pass
    else:
        raise AssertionError("invalid existing shared FPM master was accepted")
    assert pool.read_bytes() == modified
    assert stat.S_IMODE(pool.stat().st_mode) == 0o640
    bad_pool.unlink()
    second = stage(BOT_IDS[1], "8.2")
    assert second["changed"] and second["active"] is False
    try:
        stage(BOT_IDS[1], "8.5")
    except ValueError:
        pass
    else:
        raise AssertionError("duplicate bot pools across PHP masters were accepted")
    alternate = APPLY.apply(
        BOT_IDS[1], "8.5", root / "alternate-managed-pools", binary,
        root / "alternate-managed-logs", worktrees, runs, runtime_root, bootstrap)
    assert alternate["phpVersion"] == "8.5" and alternate["active"] is False
    return config_root


def validate_shared_master(binary, root, config_root):
    MASTER_TEST.verify(root, config_root, BOT_IDS, binary)


def cleanup():
    for user in reversed(created_users):
        subprocess.run(["userdel", user], check=False)
    for group in reversed(created_groups):
        exists = subprocess.run(["getent", "group", group], check=False,
                                stdout=subprocess.DEVNULL).returncode == 0
        if exists:
            subprocess.run(["groupdel", group], check=False)


def main():
    if os.geteuid() != 0:
        raise RuntimeError("FPM pool parser test requires root to create fixture users")
    try:
        with tempfile.TemporaryDirectory(prefix="t4-fpm-pools-") as directory:
            root = Path(directory)
            validate_pools(fpm_binary(), root)
            for arguments in (("../8863203143", "8.2"), ("7654321098", "9.0"),
                              ("7654321098", "8.2", "/t4panel/../escape")):
                try:
                    POOL.render(*arguments)
                except ValueError:
                    continue
                raise AssertionError(f"accepted invalid pool arguments: {arguments!r}")
    finally:
        cleanup()
    print("shared PHP-FPM pool config validates and keeps bot pools isolated")


if __name__ == "__main__":
    main()
