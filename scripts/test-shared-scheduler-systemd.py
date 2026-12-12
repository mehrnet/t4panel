#!/usr/bin/env python3
"""Install the packaged scheduler unit on the isolated GitHub Actions host."""
import grp
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import time


REPO = Path(__file__).resolve().parents[1]
ROSTER_MODULE = importlib.util.spec_from_file_location(
    "t4panel_scheduler_roster", REPO / "scripts/t4panel_scheduler_roster.py")
ROSTER = importlib.util.module_from_spec(ROSTER_MODULE)
ROSTER_MODULE.loader.exec_module(ROSTER)
import t4panel_scheduler_control as scheduler_control

BOTS = (("8863203143", "8.5"), ("8973044179", "8.6"))
ENTRYPOINTS = {"8863203143": "cronbot/run.php", "8973044179": "cron/cron.php"}
UNIT = "t4panel-scheduler.service"
ROOTS = tuple(Path(path) for path in (
    "/etc/t4panel-scheduler", "/etc/t4panel/php-fpm",
    "/var/lib/t4panel-lifecycle", "/var/lib/t4panel-scheduler",
    "/run/t4panel-runtime", "/run/t4panel-scheduler", "/var/log/t4panel-scheduler-output", "/t4panel",
    "/opt/t4panel-agent", "/opt/t4panel/runtime/php", "/opt/t4panel/php",
    "/usr/local/libexec/t4panel", "/etc/systemd/system/t4panel-scheduler.service.d"))
UNIT_PATH = Path("/etc/systemd/system") / UNIT
EXTERNAL_UNIT = "botsaz-zone-scheduler.service"
EXTERNAL_PATH = UNIT_PATH.parent / EXTERNAL_UNIT
LOCK_PATHS = tuple(Path("/run/lock") / f"t4panel-{bot}-php.lock" for bot, _ in BOTS)
created_users, created_groups = [], []
PINNED = os.environ.get('T4PANEL_TEST_PINNED_SCHEDULER') == '1'
PIN = Path('/etc/t4panel-scheduler/scheduler-binary.sha256')
PINNED_BINARY = Path('/opt/t4panel-agent/releases/824b603/t4panel-agent')


def command(args, *, check=True):
    return subprocess.run(args, check=check, text=True, capture_output=True)


def ensure_identity(name):
    try:
        group = grp.getgrnam(name)
    except KeyError:
        command(["groupadd", "--system", name])
        created_groups.append(name)
        group = grp.getgrnam(name)
    try:
        user = pwd.getpwnam(name)
    except KeyError:
        command(["useradd", "--system", "--no-create-home", "--home-dir", "/nonexistent",
                 "--shell", "/usr/sbin/nologin", "--gid", name, name])
        created_users.append(name)
        user = pwd.getpwnam(name)
    if user.pw_uid == 0 or user.pw_gid != group.gr_gid:
        raise RuntimeError(f"unsafe test identity {name}")
    return user, group


def preflight(agent):
    if os.geteuid() != 0 or not Path("/run/systemd/system").is_dir():
        raise RuntimeError("rehearsal needs root on an isolated systemd host")
    if (UNIT_PATH.exists() or EXTERNAL_PATH.exists() or EXTERNAL_PATH.is_symlink()
            or any(path.exists() or path.is_symlink()
                                  for path in (*ROOTS, *LOCK_PATHS))):
        raise RuntimeError("refusing to overwrite an existing scheduler fixture")
    if not agent.is_file() or not os.access(agent, os.X_OK):
        raise RuntimeError("CI-built agent binary is missing or not executable")
    if not Path("/usr/bin/php").is_file():
        raise RuntimeError("CI PHP CLI package is required")


def mkdir(path, mode=0o755):
    path.mkdir(parents=True, mode=mode)
    path.chmod(mode)


def write(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(mode)


def pin_scheduler(agent):
    mkdir(PINNED_BINARY.parent)
    shutil.copyfile(agent, PINNED_BINARY)
    PINNED_BINARY.chmod(0o755)
    digest = hashlib.sha256(PINNED_BINARY.read_bytes()).hexdigest()
    write(PIN, f'{digest}  {PINNED_BINARY}\n')
    dropin = Path('/etc/systemd/system/t4panel-scheduler.service.d/persistent-output.conf')
    write(dropin, '[Service]\n'
          f'ExecStartPre=/usr/bin/sha256sum --status --strict --check {PIN}\n'
          f'ExecStart=\nExecStart={PINNED_BINARY} scheduler\n')


def install_fixture(agent):
    ensure_identity("t4panel-agent")
    agent_path = Path("/opt/t4panel-agent/current/t4panel-agent")
    mkdir(agent_path.parent)
    shutil.copyfile(agent, agent_path)
    agent_path.chmod(0o755)
    mkdir(Path("/etc/t4panel-scheduler"))
    mkdir(Path("/var/lib/t4panel-scheduler"), 0o700)
    mkdir(Path("/run/t4panel-scheduler"), 0o750)
    write(Path("/var/lib/t4panel-scheduler/fault-reservations.json"),
          json.dumps({"schema": 1, "bots": [BOTS[0][0]]}), 0o600)
    write(Path("/var/lib/t4panel-scheduler/fault-reservations.initialized"),
          json.dumps({"schema": 1, "bots": []}), 0o600)
    command(["python3", str(REPO / "scripts/provision-scheduler-state.py"),
             "--seal-existing-offline-zone"])
    write(Path("/etc/t4panel-scheduler/bots.json"), json.dumps({
        "schema": 1, "botIds": [bot for bot, _ in BOTS],
        "revisions": {BOTS[1][0]: "2" * 32}}))
    mkdir(Path("/etc/t4panel/php-fpm"))
    mkdir(Path("/var/lib/t4panel-lifecycle"))
    mkdir(Path("/run/t4panel-runtime"))
    mkdir(Path("/t4panel"))
    mkdir(Path("/opt/t4panel/runtime/php"))
    bootstrap = Path("/opt/t4panel/runtime/php/bootstrap.php")
    shutil.copyfile(REPO / "deploy/runtime/php/bootstrap.php", bootstrap)
    bootstrap.chmod(0o644)
    mkdir(Path("/usr/local/libexec/t4panel"))
    for source in (REPO / "deploy/shared-scheduler/run-cron.py",
                   REPO / "deploy/shared-scheduler/t4panel_scheduler_entrypoint.py",
                   REPO / "scripts/t4panel_scheduler_cgroup.py",
                   REPO / "scripts/t4panel_scheduler_cli.py",
                   REPO / "scripts/t4panel_scheduler_output.py",
                   REPO / "scripts/t4panel_scheduler_external.py",
                   REPO / "scripts/check-t4panel-lifecycle.py",
                   REPO / "scripts/check-t4panel-scheduler-owner.py",
                   REPO / "scripts/t4panel_scheduler_owner.py"):
        destination = Path("/usr/local/libexec/t4panel") / Path(source).name
        shutil.copyfile(source, destination)
        destination.chmod(0o755)

    for bot, version in BOTS:
        user, group = ensure_identity("t4b" + bot)
        tree = Path("/t4panel") / bot
        cron = tree / Path(ENTRYPOINTS[bot]).parent
        mkdir(tree, 0o750)
        mkdir(cron, 0o750)
        os.chown(tree, user.pw_uid, group.gr_gid)
        os.chown(cron, user.pw_uid, group.gr_gid)
        entry = tree / ENTRYPOINTS[bot]
        write(entry, "<?php\n$status = file_get_contents('/proc/self/status');\n"
              "$cap = preg_match('/^CapEff:\\s*([0-9a-f]+)$/m', $status, $matches) "
              "? $matches[1] : 'missing';\n"
              "echo 'stdout-' . getenv('T4PANEL_BOT_ID') . \"\\n\";\n"
              "fwrite(STDERR, 'stderr-' . getenv('T4PANEL_BOT_ID') . \"\\n\");\n"
              "file_put_contents(__DIR__ . '/observed', "
              "getenv('T4PANEL_BOT_ID') . '|' . PHP_VERSION . '|' . getenv('PHPRC') . "
              "'|' . getcwd() . '|' . $cap . \"\\n\", FILE_APPEND | LOCK_EX);\n")
        os.chown(entry, user.pw_uid, group.gr_gid)
        write(Path("/etc/t4panel-scheduler/entrypoints") / f"{bot}.json", json.dumps({
            "schema": 1, "botId": bot, "path": ENTRYPOINTS[bot]}))
        pool_dir = Path("/etc/t4panel/php-fpm") / version / "pools"
        pool_dir.mkdir(parents=True, exist_ok=True)
        write(pool_dir / f"{bot}.conf", f"; Generated for PHP {version}\n")
        runtime = Path("/run/t4panel-runtime") / bot
        mkdir(runtime, 0o750)
        os.chown(runtime, 0, group.gr_gid)
        lock = runtime / "execution.lock"
        write(lock, "", 0o640)
        os.chown(lock, 0, group.gr_gid)
        scheduler_lock = Path("/run/lock") / f"t4panel-{bot}-php.lock"
        write(scheduler_lock, "", 0o600)
        os.chown(scheduler_lock, 0, 0)
        write(Path("/var/lib/t4panel-lifecycle") / f"{bot}.json", json.dumps({
            "schema": 1, "botId": bot, "state": "running", "updatedAt": int(time.time())}))
        write(Path("/var/lib/t4panel-lifecycle") / f"scheduler-owner-{bot}.json", json.dumps({
            "schema": 1, "botId": bot, "owner": "shared"}))

    for version in sorted({version for _, version in BOTS}):
        php_root = Path("/opt/t4panel/php") / version
        mkdir(php_root / "usr/bin")
        mkdir(php_root / "config/conf.d")
        write(php_root / "config/php.ini", "")
        wrapper = php_root / "usr/bin" / f"php{version}"
        write(wrapper, f"#!/bin/sh\n[ \"$PHPRC\" = {php_root}/config/php.ini ] || exit 78\n"
              "exec /usr/bin/php \"$@\"\n", 0o755)

    shutil.copyfile(REPO / "deploy/shared-scheduler/t4panel-scheduler.service", UNIT_PATH)
    UNIT_PATH.chmod(0o644)
    if PINNED:
        pin_scheduler(agent)
    command(["systemctl", "daemon-reload"])


def verify_unit():
    expected = {"ProtectSystem": "strict", "ProtectHome": "yes", "NoNewPrivileges": "yes",
                "PrivateTmp": "yes", "KillMode": "process", "Delegate": "yes"}
    for key, value in expected.items():
        result = command(["systemctl", "show", UNIT, f"--property={key}", "--value"])
        if result.stdout.strip() != value:
            raise RuntimeError(f"scheduler service {key} is {result.stdout.strip()!r}")
    capabilities = command([
        "systemctl", "show", UNIT, "--property=CapabilityBoundingSet", "--value"]
    ).stdout.lower().split()
    expected_capabilities = {"cap_dac_read_search", "cap_setuid", "cap_setgid"}
    if set(capabilities) != expected_capabilities:
        raise RuntimeError(f"scheduler service has unexpected capabilities: {capabilities!r}")
    ambient = command([
        "systemctl", "show", UNIT, "--property=AmbientCapabilities", "--value"]
    ).stdout.lower().split()
    if set(ambient) != expected_capabilities:
        raise RuntimeError(f"scheduler service has unexpected ambient capabilities: {ambient!r}")
    if PINNED:
        valid = PIN.read_text()
        PIN.write_text('0' * 64 + '  ' + str(PINNED_BINARY) + '\n')
        rejected = command(['systemctl', 'start', UNIT], check=False)
        if rejected.returncode == 0:
            raise RuntimeError('scheduler accepted an unpinned binary')
        PIN.write_text(valid)
        command(['systemctl', 'reset-failed', UNIT])
    command(["systemctl", "start", UNIT])
    expected_php = command(["/usr/bin/php", "-r", "echo PHP_VERSION;"]).stdout.strip()
    deadline = time.monotonic() + 75
    while time.monotonic() < deadline:
        complete = True
        for bot, _ in BOTS:
            path = Path("/var/lib/t4panel-scheduler") / f"{bot}.json"
            try:
                complete &= json.loads(path.read_text()).get("succeeded", 0) > 0
            except (OSError, json.JSONDecodeError):
                complete = False
        if complete and all((Path("/t4panel") / bot / Path(ENTRYPOINTS[bot]).parent / "observed").is_file()
                            for bot, _ in BOTS):
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("installed scheduler did not execute both tenant crons")
    for bot, version in BOTS:
        observed = (Path("/t4panel") / bot / Path(ENTRYPOINTS[bot]).parent / "observed").read_text().strip().split("|")
        expected_ini = ("/etc/php/8.2/cli/php.ini" if version == "8.2"
                        else f"/opt/t4panel/php/{version}/config/php.ini")
        if (len(observed) != 5 or observed[0] != bot or observed[1] != expected_php
                or observed[2:4] != [expected_ini, str(Path("/t4panel") / bot / Path(ENTRYPOINTS[bot]).parent)]
                or observed[4] != "0000000000000000"):
            raise RuntimeError(f"tenant {bot} ran with unexpected runtime: {observed!r}")
        state = json.loads((Path("/var/lib/t4panel-scheduler") / f"{bot}.json").read_text())
        if state["succeeded"] < 1 or state["exit_code"] != 0:
            raise RuntimeError(f"scheduler did not record successful tenant {bot}: {state!r}")
        output = Path("/var/log/t4panel-scheduler-output") / f"{bot}.cron.log"
        data = output.read_text()
        if (f"stdout-{bot}" not in data or f"stderr-{bot}" not in data
                or any(f"stdout-{peer}" in data for peer, _ in BOTS if peer != bot)
                or output.stat().st_mode & 0o777 != 0o640):
            raise RuntimeError(f"scheduler output was not bounded and isolated for {bot}")
        checked = json.loads(command([
            "/usr/local/libexec/t4panel/run-cron.py", "--check", bot]).stdout)
        if (checked.get("botId") != bot or checked.get("phpVersion") != version
                or checked.get("entrypoint") != str(Path("/t4panel") / bot / ENTRYPOINTS[bot])):
            raise RuntimeError(f"scheduler readiness selected the wrong PHP version: {checked!r}")
    roster = ROSTER.Roster()
    peer_revision = roster.revision(BOTS[1][0])
    already_enabled = scheduler_control.control("enable", BOTS[0][0], roster)
    if not already_enabled["enabled"] or not already_enabled["applied"]:
        raise RuntimeError(f"legacy enabled roster entry was not acknowledged: {already_enabled!r}")
    if roster.revision(BOTS[0][0]) is None:
        raise RuntimeError("legacy enabled roster entry did not gain a revision")
    peer_state_path = Path("/var/lib/t4panel-scheduler") / f"{BOTS[1][0]}.json"
    disabled_result = scheduler_control.control("disable", BOTS[0][0], roster)
    if disabled_result["enabled"] or not disabled_result["applied"]:
        raise RuntimeError(f"scheduler did not apply the bot disable request: {disabled_result!r}")
    if disabled_result["pendingDrain"] or roster.revision(BOTS[0][0]) is not None:
        raise RuntimeError("idle acknowledged disable retained its roster revision")
    if not peer_revision or roster.revision(BOTS[1][0]) != peer_revision:
        raise RuntimeError("retiring one bot changed its peer revision")
    repeated = scheduler_control.control("disable", BOTS[0][0], roster)
    if (repeated["enabled"] or not repeated["applied"] or repeated["pendingDrain"]
            or roster.revision(BOTS[0][0]) is not None):
        raise RuntimeError(f"repeated disable did not safely acknowledge: {repeated!r}")
    command(["systemctl", "restart", UNIT])
    repeated = scheduler_control.control("disable", BOTS[0][0], roster)
    if (repeated["enabled"] or not repeated["applied"] or repeated["pendingDrain"]
            or roster.revision(BOTS[0][0]) is not None
            or roster.revision(BOTS[1][0]) != peer_revision):
        raise RuntimeError(f"disable retry after restart was not isolated: {repeated!r}")
    disabled_status_path = Path("/run/t4panel-scheduler") / f"{BOTS[0][0]}.json"
    disabled = json.loads(disabled_status_path.read_text())
    if disabled.get("enabled") is not False:
        raise RuntimeError("scheduler status did not acknowledge a one-bot roster change")
    disabled_state_path = Path("/var/lib/t4panel-scheduler") / f"{BOTS[0][0]}.json"
    disabled_attempts = json.loads(disabled_state_path.read_text())["attempts"]
    peer = json.loads(peer_state_path.read_text())
    peer_attempts = peer["attempts"]
    deadline = time.monotonic() + 70
    while time.monotonic() < deadline:
        peer = json.loads(peer_state_path.read_text())
        if peer.get("attempts", 0) > peer_attempts:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("enabled peer did not continue after a roster change")
    disabled_state = json.loads(disabled_state_path.read_text())
    if disabled_state["attempts"] != disabled_attempts:
        raise RuntimeError("a disabled bot received another scheduled run")
    enabled_result = scheduler_control.control("enable", BOTS[0][0], roster)
    if (not enabled_result["enabled"] or not enabled_result["applied"]
            or enabled_result.get("phpVersion") != BOTS[0][1]):
        raise RuntimeError(f"scheduler did not re-enable the tenant: {enabled_result!r}")
    if roster.read() != sorted(bot for bot, _ in BOTS):
        raise RuntimeError("scheduler roster could not re-enable the tenant atomically")
    active = command(["systemctl", "is-active", UNIT]).stdout.strip()
    if active != "active":
        raise RuntimeError(f"scheduler unit is not active: {active}")
    command(["systemctl", "stop", UNIT])
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if not any(scheduler_control.runner_active(bot) for bot, _ in BOTS):
            break
        time.sleep(0.25)
    else:
        raise RuntimeError("scheduler fixture left a cron child running after service stop")
    verify_external_guard()


def verify_external_guard():
    EXTERNAL_PATH.write_text("[Service]\nType=simple\nExecStart=/usr/bin/sleep infinity\n")
    try:
        command(["systemctl", "daemon-reload"])
        for state in ("inactive", "active"):
            if state == "active":
                command(["systemctl", "start", EXTERNAL_UNIT])
            for bot, _ in BOTS:
                result = command(["/usr/local/libexec/t4panel/run-cron.py", bot], check=False)
                if result.returncode != 74 or "coordinated per-bot handoff" not in result.stderr:
                    raise AssertionError(f"{state} external scheduler did not fence {bot}")
    finally:
        command(["systemctl", "stop", EXTERNAL_UNIT], check=False)
        EXTERNAL_PATH.unlink(missing_ok=True)
        command(["systemctl", "daemon-reload"], check=False)
    print("cron runner rejected inactive and active uncoordinated Botsaz scheduler")


def cleanup():
    command(["systemctl", "stop", UNIT], check=False)
    UNIT_PATH.unlink(missing_ok=True)
    command(["systemctl", "daemon-reload"], check=False)
    for path in reversed(ROOTS):
        shutil.rmtree(path, ignore_errors=True)
    for path in LOCK_PATHS:
        path.unlink(missing_ok=True)
    for user in reversed(created_users):
        command(["userdel", user], check=False)
    for group in reversed(created_groups):
        command(["groupdel", group], check=False)
    for parent in (Path("/etc/t4panel"), Path("/opt/t4panel")):
        try:
            parent.rmdir()
        except OSError:
            pass


def diagnostics():
    for args in (["systemctl", "status", UNIT, "--no-pager"],
                 ["journalctl", "-u", UNIT, "--no-pager", "-n", "100"]):
        result = command(args, check=False)
        sys.stderr.write(result.stdout + result.stderr)
    for root in (Path("/run/t4panel-scheduler"), Path("/var/lib/t4panel-scheduler")):
        for bot, _ in BOTS:
            path = root / f"{bot}.json"
            if path.exists():
                sys.stderr.write(f"{path}: {path.read_text()}\n")


def main():
    if len(sys.argv) != 2:
        raise RuntimeError("pass the CI-built t4panel-agent binary")
    agent = Path(sys.argv[1]).resolve()
    preflight(agent)
    try:
        install_fixture(agent)
        verify_unit()
    except Exception:
        diagnostics()
        raise
    finally:
        cleanup()
    print("installed shared scheduler systemd sandbox executed both test tenants")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"shared scheduler systemd rehearsal: {error}", file=sys.stderr)
        raise SystemExit(1)
