#!/usr/bin/env python3
"""Exercise per-bot execution setup and drain locking with PHP CLI."""
import fcntl
import os
from pathlib import Path
import select
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ROOT / "deploy/runtime/php/bootstrap.php"


def tenant_environment(bot, worktrees, runtime_root):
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


def verify_lock(binary, runtime, env, root):
    script = php_script(root, "in-flight.php", "echo 'running'; usleep(700000);")
    command = [binary, "-d", "auto_prepend_file=" + str(BOOTSTRAP),
               str(script)]
    process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    try:
        if not select.select([process.stdout], [], [], 5)[0]:
            raise AssertionError("PHP did not enter the bot bootstrap")
        if process.stdout.readline() != "running":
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


def main():
    binary = shutil.which("php")
    if not binary:
        raise RuntimeError("PHP CLI is not installed in the CI environment")
    with tempfile.TemporaryDirectory(prefix="t4-runtime-bootstrap-") as directory:
        root = Path(directory)
        worktrees, runtime_root = root / "bots", root / "runtime"
        worktrees.mkdir()
        runtime_root.mkdir()
        runtime, env = tenant_environment("8863203143", worktrees, runtime_root)
        verify_lock(binary, runtime, env, root)
        (runtime / "draining").touch()
        stopped = php_run(binary, env, root, "draining.php", "echo 'must not run';")
        assert stopped.returncode == 75 and not stopped.stdout
        _, other_env = tenant_environment("8973044179", worktrees, runtime_root)
        other = php_run(binary, other_env, root, "other-bot.php",
                        "echo isset($lock) ? 'leaked' : T4PANEL_BOT_ID;")
        assert other.returncode == 0 and other.stdout == "8973044179"
        invalid = dict(env, T4PANEL_BOT_ROOT=str(worktrees / "8973044179"))
        invalid_result = php_run(binary, invalid, root, "invalid.php", "echo 'must not run';")
        assert invalid_result.returncode == 78
        (runtime / "draining").unlink()
        (runtime / "execution.lock").unlink()
        missing_lock = php_run(binary, env, root, "missing-lock.php", "echo 'must not run';")
        assert missing_lock.returncode == 74 and not missing_lock.stdout
    print("bot-scoped PHP bootstrap, drain gate and request lock passed")


if __name__ == "__main__":
    main()
