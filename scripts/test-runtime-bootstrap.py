#!/usr/bin/env python3
"""Exercise per-bot execution setup and drain locking with PHP CLI."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ROOT / "deploy/runtime/php/bootstrap.php"


def tenant_environment(bot, worktrees, runtime_root, lifecycle_root):
    worktree = worktrees / bot
    runtime = runtime_root / bot
    (worktree / "tmp").mkdir(parents=True, exist_ok=True)
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "execution.lock").touch()
    env = dict(os.environ)
    env.update({
        "T4PANEL_BOT_ID": bot,
        "T4PANEL_TENANT_ROOT": str(worktrees),
        "T4PANEL_BOT_ROOT": str(worktree),
        "T4PANEL_RUNTIME_ROOT": str(runtime_root),
        "T4PANEL_RUNTIME_DIR": str(runtime),
        "T4PANEL_LIFECYCLE_STATE_ROOT": str(lifecycle_root),
    })
    return runtime, env


def php_script(root, name, code):
    script = root / name
    script.write_text("<?php\n" + code + "\n")
    return script


def php_run(binary, env, root, name, code):
    script = php_script(root, name, code)
    return subprocess.run(
        [binary, "-d", "auto_prepend_file=" + str(BOOTSTRAP), str(script)],
        env=env, capture_output=True, text=True, check=False,
    )


def verify_legacy_paths(binary, env, root, expected):
    untrusted = dict(env, BOTSAZ_INSTANCE_DIR='/wrong/instance', BOTSAZ_RELEASE_DIR='/wrong/release')
    code = ("echo json_encode([BOTSAZ_INSTANCE_DIR, BOTSAZ_RELEASE_DIR, "
            "getenv('BOTSAZ_INSTANCE_DIR'), getenv('BOTSAZ_RELEASE_DIR'), "
            "$_ENV['BOTSAZ_INSTANCE_DIR'], $_ENV['BOTSAZ_RELEASE_DIR']]);")
    result = php_run(binary, untrusted, root, 'legacy-paths.php', code)
    assert result.returncode == 0 and json.loads(result.stdout) == [str(expected)] * 6


def verify_lock(binary, runtime, env, root):
    marker = root / "started"
    running_env = dict(env, T4_TEST_STARTED=str(marker))
    code = "file_put_contents(getenv('T4_TEST_STARTED'), 'running'); usleep(2000000);"
    script = php_script(root, "in-flight.php", code)
    command = [binary, "-d", "auto_prepend_file=" + str(BOOTSTRAP),
               str(script)]
    process = subprocess.Popen(command, env=running_env, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 5
        while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        if not marker.exists():
            raise AssertionError("PHP did not enter the bot bootstrap")
        with (runtime / "execution.lock").open("rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                raise AssertionError("in-flight PHP did not hold a shared execution lock")
        if process.wait(timeout=5) != 0:
            raise AssertionError(process.stderr.read())
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def verify_shutdown_lock(binary, runtime, env, root):
    marker = root / 'shutdown-started'
    running_env = dict(env, T4_TEST_STARTED=str(marker))
    code = ("register_shutdown_function(static function () { "
            "file_put_contents(getenv('T4_TEST_STARTED'), 'running'); usleep(2000000); });")
    script = php_script(root, 'shutdown.php', code)
    process = subprocess.Popen([binary, '-d', 'auto_prepend_file=' + str(BOOTSTRAP), str(script)],
                               env=running_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 5
        while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        if not marker.exists():
            raise AssertionError('PHP did not enter its shutdown callback')
        with (runtime / 'execution.lock').open('rb') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                raise AssertionError('PHP shutdown callback outlived its execution lock')
        if process.wait(timeout=5) != 0:
            raise AssertionError(process.stderr.read())
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def main():
    binary = shutil.which("php")
    if not binary:
        raise RuntimeError("PHP CLI is not installed in the CI environment")
    with tempfile.TemporaryDirectory(prefix="t4-runtime-bootstrap-") as directory:
        root = Path(directory)
        worktrees, runtime_root, lifecycle_root = root / "bots", root / "runtime", root / "lifecycle"
        worktrees.mkdir()
        runtime_root.mkdir()
        lifecycle_root.mkdir(mode=0o755)
        runtime, env = tenant_environment("8863203143", worktrees, runtime_root, lifecycle_root)
        verify_legacy_paths(binary, env, root, worktrees / '8863203143')
        verify_lock(binary, runtime, env, root)
        verify_shutdown_lock(binary, runtime, env, root)
        (runtime / "draining").touch()
        stopped = php_run(binary, env, root, "draining.php", "echo 'must not run';")
        assert stopped.returncode == 75 and not stopped.stdout
        (runtime / "draining").unlink()
        state = lifecycle_root / "8863203143.json"
        state.write_text('{"schema":1,"botId":"8863203143","state":"stopped","updatedAt":1}\n')
        os.chmod(state, 0o644)
        durable_stop = php_run(binary, env, root, "durable-stop.php", "echo 'must not run';")
        assert durable_stop.returncode == 75 and not durable_stop.stdout
        state.write_text('{"schema":1,"botId":"8863203143","state":"starting","updatedAt":2}\n')
        starting = php_run(binary, env, root, "starting.php", "echo 'must not run';")
        assert starting.returncode == 75 and not starting.stdout
        state.unlink()
        guard = ROOT / 'scripts/check-t4panel-lifecycle.py'
        guard_env = dict(os.environ, T4PANEL_LIFECYCLE_STATE_ROOT=str(lifecycle_root))
        intent = lifecycle_root / '8863203143.migration-intent'
        intent.touch(mode=0o600)
        fenced = php_run(binary, env, root, 'migration-fenced.php', "echo 'must not run';")
        assert fenced.returncode == 75 and not fenced.stdout
        assert subprocess.run([sys.executable, guard, '8863203143'], env=guard_env, check=False).returncode == 75
        _, other_env = tenant_environment("8973044179", worktrees, runtime_root, lifecycle_root)
        verify_legacy_paths(binary, other_env, root, worktrees / '8973044179')
        peer = php_run(binary, other_env, root, 'migration-peer.php', "echo 'peer';")
        assert peer.returncode == 0 and peer.stdout == 'peer'
        state.write_text('{"schema":1,"botId":"8863203143","state":"running","updatedAt":3}\n')
        os.chmod(state, 0o644)
        assert php_run(binary, env, root, 'migration-running.php', "echo 'must not run';").returncode == 75
        assert subprocess.run([sys.executable, guard, '8863203143'], env=guard_env, check=False).returncode == 75
        state.unlink()
        intent.unlink()
        fence = lifecycle_root / '8863203143.migration-fence'
        fence.symlink_to('missing')
        assert php_run(binary, env, root, 'migration-symlink.php', "echo 'must not run';").returncode == 75
        assert subprocess.run([sys.executable, guard, '8863203143'], env=guard_env, check=False).returncode == 75
        fence.unlink()
        other = php_run(binary, other_env, root, "other-bot.php",
                        "echo isset($lock) ? 'leaked' : T4PANEL_BOT_ID;")
        assert other.returncode == 0 and other.stdout == "8973044179"
        invalid = dict(env, T4PANEL_BOT_ROOT=str(worktrees / "8973044179"))
        invalid_result = php_run(binary, invalid, root, "invalid.php", "echo 'must not run';")
        assert invalid_result.returncode == 78
        (runtime / "execution.lock").unlink()
        missing_lock = php_run(binary, env, root, "missing-lock.php", "echo 'must not run';")
        assert missing_lock.returncode == 74 and not missing_lock.stdout
    print("bot-scoped PHP bootstrap, durable lifecycle gate and request lock passed")


if __name__ == "__main__":
    main()
