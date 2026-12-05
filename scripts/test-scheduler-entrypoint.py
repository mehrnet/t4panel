#!/usr/bin/env python3
"""Exercise bot-scoped scheduler entrypoint validation on an isolated runner."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile


REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "scheduler_entrypoint", REPO / "deploy/shared-scheduler/t4panel_scheduler_entrypoint.py")
entrypoint = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(entrypoint)
BOT = "7654321101"


def rejects(callback):
    try:
        callback()
    except (OSError, ValueError):
        return
    raise AssertionError("unsafe scheduler entrypoint was accepted")


def document(path):
    return json.dumps({"schema": 1, "botId": BOT, "path": path})


def main():
    if os.geteuid() != 0:
        raise RuntimeError("fixture requires root on an isolated CI runner")
    with tempfile.TemporaryDirectory(prefix="t4panel-entrypoint-") as temporary:
        root = Path(temporary)
        configs, tree = root / "configs", root / BOT
        configs.mkdir(mode=0o755)
        tree.mkdir(mode=0o750)
        cron = tree / "cron"
        cron.mkdir(mode=0o750)
        script = cron / "cron.php"
        script.write_text("<?php\n")
        config = configs / f"{BOT}.json"
        rejects(lambda: entrypoint.read(BOT, configs))
        config.write_text(document("cron/cron.php"))
        config.chmod(0o644)
        parts = entrypoint.read(BOT, configs)
        assert entrypoint.resolve(tree, parts, 0, 0) == script
        for path in ("../other.php", "/etc/passwd.php", "cron//cron.php", "cron/../x.php",
                     "cron/cron.txt", "cron\\cron.php", "x" * 513 + ".php"):
            config.write_text(document(path))
            rejects(lambda: entrypoint.read(BOT, configs))
        config.write_text('{"schema":1,"schema":1,"botId":"7654321101","path":"cron/cron.php"}')
        rejects(lambda: entrypoint.read(BOT, configs))
        config.write_text(json.dumps({"schema": True, "botId": BOT, "path": "cron/cron.php"}))
        rejects(lambda: entrypoint.read(BOT, configs))
        config.write_text(json.dumps({"schema": 1, "botId": "7654321102", "path": "cron/cron.php"}))
        rejects(lambda: entrypoint.read(BOT, configs))
        config.write_text(document("cron/cron.php"))
        config.chmod(0o666)
        rejects(lambda: entrypoint.read(BOT, configs))
        config.chmod(0o644)
        configs.chmod(0o777)
        rejects(lambda: entrypoint.read(BOT, configs))
        configs.chmod(0o755)
        script.unlink()
        script.symlink_to("/etc/passwd")
        rejects(lambda: entrypoint.resolve(tree, parts, 0, 0))
        script.unlink()
        script.write_text("<?php\n")
        (tree / "hardlink.php").hardlink_to(script)
        rejects(lambda: entrypoint.resolve(tree, parts, 0, 0))
        assert entrypoint.read(BOT, configs) == ["cron", "cron.php"]
        config.unlink()
        config.symlink_to("/etc/passwd")
        rejects(lambda: entrypoint.read(BOT, configs))
    print("scheduler entrypoint scope and path validation passed")


if __name__ == "__main__":
    main()
