#!/usr/bin/env python3
"""Exercise shared PHP selection, lifecycle fencing and owner isolation."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
from threading import Thread

import t4panel_php_control as php

ROOT = Path(__file__).resolve().parents[1]
BOT, PEER = "8863203143", "8973044179"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


LIFECYCLE = load("php_fixture_lifecycle", ROOT / "scripts/test-t4panel-lifecycle.py")
BRIDGE = load("php_fixture_bridge", ROOT / "deploy/t4panel-php-control.py")


class Reconciler:
    def __init__(self, manager):
        self.manager = manager
        self.versions = {BOT: "8.5", PEER: "8.2"}
        self.fail = None

    def current_version(self, bot):
        return self.versions.get(bot)

    def reconcile(self, bot, version):
        state = self.manager.state(bot)
        assert state["state"] == "stopped" and state["draining"] and state["publicRoute"] == "disabled"
        if self.fail == "before":
            self.fail = None
            raise RuntimeError("injected failure")
        self.versions[bot] = version
        if self.fail == "journal":
            (self.manager.fpm_transaction_root / (bot + ".json")).touch()
            self.fail = None
            raise RuntimeError("injected interrupted transaction")
        return {"botId": bot, "phpVersion": version}


def exercise(manager, reconciler):
    manager.start(BOT)
    check = lambda _version: None
    assert php.status(BOT, manager, reconciler)["phpVersion"] == "8.5"
    assert not php.change(BOT, "8.5", manager, reconciler, check=check)["changed"]
    assert php.change(BOT, "8.4", manager, reconciler, check=check)["changed"]
    assert manager.state(BOT)["state"] == "running" and reconciler.versions[PEER] == "8.2"
    reconciler.fail = "before"
    try:
        php.change(BOT, "8.3", manager, reconciler, check=check)
    except RuntimeError:
        pass
    else:
        raise AssertionError("injected FPM failure was ignored")
    assert manager.state(BOT)["state"] == "running" and reconciler.versions[BOT] == "8.4"
    reconciler.fail = "journal"
    try:
        php.change(BOT, "8.3", manager, reconciler, check=check)
    except RuntimeError:
        pass
    else:
        raise AssertionError("interrupted FPM transaction was ignored")
    assert manager.state(BOT)["state"] == "stopped" and manager._marker_exists(BOT)
    try:
        manager.start(BOT)
    except RuntimeError:
        pass
    else:
        raise AssertionError("unresolved FPM transaction did not fence start")
    (manager.fpm_transaction_root / (BOT + ".json")).unlink()
    manager.start(BOT)
    manager.stop(BOT)
    assert php.change(BOT, "8.5", manager, reconciler, check=check)["changed"]
    assert manager.state(BOT)["state"] == "stopped"


def bridge(manager, reconciler):
    left, right = socket.socketpair()
    errors = []
    def serve():
        try:
            BRIDGE.serve(right, uid=os.geteuid(), manager_factory=lambda: manager,
                         reconciler_factory=lambda: reconciler)
        except Exception as error:
            errors.append(error)
        finally:
            right.close()
    thread = Thread(target=serve)
    thread.start()
    left.sendall(json.dumps({"action": "status", "botId": BOT}).encode() + b"\n")
    left.shutdown(socket.SHUT_WR)
    response = left.makefile("rb").read()
    left.close()
    thread.join(timeout=10)
    assert not errors and json.loads(response)["data"]["phpVersion"] == "8.5"
    for request in ({"action": "status", "botId": "123"},
                    {"action": "status", "botId": BOT, "extra": True},
                    {"action": "change", "botId": BOT, "version": 85}):
        try:
            BRIDGE.parse(request)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid socket request was accepted")


with tempfile.TemporaryDirectory(prefix="t4panel-shared-php-") as directory:
    manager, _readiness, _runtime, _locks = LIFECYCLE.fixture(Path(directory))
    reconciler = Reconciler(manager)
    exercise(manager, reconciler)
    bridge(manager, reconciler)
print("shared PHP lifecycle coordination and scoped socket checks passed")
