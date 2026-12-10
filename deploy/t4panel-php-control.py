#!/usr/bin/python3
"""Authorize bounded shared PHP control requests from the zone agent."""
import importlib.util
import json
from pathlib import Path
import pwd
import socket
import struct
import sys

from t4panel_lifecycle import Manager, Readiness, checked_bot
from t4panel_php_control import PHPUnavailable, change, load_reconciler, status
from t4panel_webhook_config import unique_fields


def manager():
    path = Path(__file__).with_name("public-router-readiness.py")
    spec = importlib.util.spec_from_file_location("t4panel_php_readiness", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = module.load_inventory().checked_config(module.CONFIG)
    return Manager(Readiness(module, config))


def parse(request):
    if not isinstance(request, dict) or request.get("action") not in ("status", "change"):
        raise ValueError("invalid PHP control request")
    required = {"action", "botId"} | ({"version"} if request["action"] == "change" else set())
    if set(request) != required:
        raise ValueError("invalid PHP control request")
    checked_bot(request["botId"])
    if request["action"] == "change" and not isinstance(request["version"], str):
        raise ValueError("invalid PHP version")
    return request


def serve(sock, *, uid=None, manager_factory=manager, reconciler_factory=load_reconciler):
    _, peer, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if peer != (pwd.getpwnam("t4panel-agent").pw_uid if uid is None else uid):
        raise ValueError("unauthorized peer")
    sock.settimeout(5)
    with sock.makefile("rb") as stream:
        line, trailing = stream.readline(257), stream.read(1)
    if len(line) > 256 or not line.endswith(b"\n") or trailing:
        raise ValueError("invalid PHP control request size")
    request = parse(json.loads(line, object_pairs_hook=unique_fields))
    sock.settimeout(360)
    control, reconciler = manager_factory(), reconciler_factory()
    if request["action"] == "status":
        result = status(request["botId"], control, reconciler)
    else:
        result = change(request["botId"], request["version"], control, reconciler)
    sock.sendall((json.dumps({"ok": True, "data": result}, separators=(",", ":")) + "\n").encode())


if __name__ == "__main__":
    connection = socket.socket(fileno=0)
    try:
        serve(connection)
    except Exception as error:
        print("t4panel PHP control failed (" + type(error).__name__ + ")", file=sys.stderr)
        code = "unavailable" if isinstance(error, PHPUnavailable) else "invalid" if isinstance(error, ValueError) else "failed"
        try:
            connection.sendall((json.dumps({"ok": False, "error": code}) + "\n").encode())
        except OSError:
            pass
