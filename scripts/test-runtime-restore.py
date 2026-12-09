#!/usr/bin/env python3
"""Check reboot-time runtime reconstruction and fail-closed states."""
import json
import os
from pathlib import Path
import tempfile

from t4panel_runtime_restore import inventory, restore

BOTS = ("8863203143", "8973044179")


class Manager:
    def __init__(self):
        self.states, self.marked = {}, []

    def _read_state(self, bot):
        state = self.states.get(bot)
        if state == "invalid":
            raise ValueError("unsafe lifecycle state")
        return state

    def _ensure_marker(self, bot):
        self.marked.append(bot)


def rejects(action):
    try:
        action()
    except (OSError, ValueError):
        return
    raise AssertionError("unsafe runtime state was accepted")


def pool(root, version, bot):
    directory = root / version / "pools"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (bot + ".conf")
    path.write_text("[fixture]\n")
    path.chmod(0o644)
    return path


def run():
    with tempfile.TemporaryDirectory() as name:
        root = Path(name) / "fpm"
        root.mkdir(mode=0o755)
        first = pool(root, "8.5", BOTS[0])
        second = pool(root, "8.2", BOTS[1])
        assert inventory(root, os.geteuid()) == list(BOTS)
        manager, provisioned = Manager(), []
        manager.states = {BOTS[0]: "running", BOTS[1]: "stopped"}
        assert restore(root, provisioned.append, manager, os.geteuid()) == list(BOTS)
        assert provisioned == list(BOTS) and manager.marked == [BOTS[1]]
        manager.states[BOTS[0]], manager.marked = "invalid", []
        rejects(lambda: restore(root, lambda _bot: None, manager, os.geteuid()))
        assert manager.marked == [BOTS[0]]
        manager.states[BOTS[0]], manager.marked = None, []
        restore(root, lambda _bot: None, manager, os.geteuid())
        assert manager.marked == list(BOTS)
        duplicate = pool(root, "8.1", BOTS[0])
        rejects(lambda: inventory(root, os.geteuid()))
        duplicate.unlink()
        second.chmod(0o666)
        rejects(lambda: inventory(root, os.geteuid()))
        second.chmod(0o644)
        second.unlink()
        second.symlink_to(first)
        rejects(lambda: inventory(root, os.geteuid()))
        second.unlink()
        (root / "8.2" / "pools" / "unexpected").write_text("x")
        rejects(lambda: inventory(root, os.geteuid()))
        assert inventory(root / "absent", os.geteuid()) == []
    print("Runtime restoration inventory and lifecycle fencing checks passed")


if __name__ == "__main__":
    run()
