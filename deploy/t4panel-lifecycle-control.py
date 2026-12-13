#!/usr/bin/python3
"""Validate agent lifecycle requests before forwarding them to the root manager."""
import json
import pwd
import socket
import struct
import subprocess
import sys


from t4panel_scheduler_roster import enrolled_bots
MANAGER = "/usr/local/libexec/t4panel/t4panel_lifecycle.py"
SCHEDULER = "/usr/local/libexec/t4panel/t4panel_scheduler_control.py"
SCHEDULER_ACTIONS = {
    "scheduler-enable": "enable",
    "scheduler-disable": "disable",
    "scheduler-status": "status",
}


def serve(sock):
    _, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != pwd.getpwnam("t4panel-agent").pw_uid:
        raise ValueError("unauthorized peer")
    sock.settimeout(5)
    with sock.makefile("rb") as stream:
        line = stream.readline(257)
        trailing = stream.read(1)
    if len(line) > 256 or not line.endswith(b"\n") or trailing:
        raise ValueError("invalid request size")
    request = json.loads(line)
    if (not isinstance(request, dict) or set(request) != {"action", "botId"}
            or request["action"] not in ("start", "stop", "status", *SCHEDULER_ACTIONS)
            or request["botId"] not in enrolled_bots()):
        raise ValueError("invalid lifecycle request")
    sock.settimeout(340)
    scheduler_action = SCHEDULER_ACTIONS.get(request["action"])
    if scheduler_action:
        result = subprocess.run(
            ["/usr/bin/python3", SCHEDULER, scheduler_action, request["botId"]],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
            timeout=30, check=False,
        )
        if result.returncode:
            message = result.stderr.decode("utf-8", "replace")
            detail = " ".join(message.split())[-768:]
            print(f"t4panel scheduler manager rejected {scheduler_action} for "
                  f"{request['botId']}: {detail or 'no diagnostic output'}", file=sys.stderr)
            readiness_error = any(
                text in message
                for text in ("not ready", "not active", "lifecycle is not running")
            )
            error = "scheduler_not_ready" if readiness_error else "scheduler_failed"
            sock.sendall((json.dumps({"ok": False, "error": error}) + "\n").encode())
            return
        data = json.loads(result.stdout)
        if (not isinstance(data, dict) or data.get("botId") != request["botId"]
                or not isinstance(data.get("enabled"), bool)
                or not isinstance(data.get("pendingDrain"), bool)
                or not isinstance(data.get("applied"), bool)):
            raise ValueError("invalid scheduler manager response")
        sock.sendall((json.dumps({"ok": True, "data": data}, separators=(",", ":")) + "\n").encode())
        return
    result = subprocess.run(
        ["/usr/bin/python3", MANAGER, request["action"], request["botId"]],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
        timeout=330, check=False,
    )
    if result.returncode:
        message = result.stderr.decode("utf-8", "replace")
        detail = " ".join(message.split())[-768:]
        print(f"t4panel lifecycle manager rejected {request['action']} for {request['botId']}: "
              f"{detail or 'no diagnostic output'}", file=sys.stderr)
        error = "bot_draining" if "remains fenced while work drains" in message else "lifecycle_failed"
        sock.sendall((json.dumps({"ok": False, "error": error}) + "\n").encode())
        return
    data = json.loads(result.stdout)
    if (not isinstance(data, dict) or data.get("botId") != request["botId"]
            or data.get("state") not in ("starting", "running", "stopping", "stopped", "unknown")):
        raise ValueError("invalid manager response")
    sock.sendall((json.dumps({"ok": True, "data": data}, separators=(",", ":")) + "\n").encode())


if __name__ == "__main__":
    connection = socket.socket(fileno=0)
    try:
        serve(connection)
    except Exception as error:
        print(f"t4panel lifecycle bridge: {error}", file=sys.stderr)
        try:
            connection.sendall(b'{"ok":false,"error":"lifecycle_unavailable"}\n')
        except OSError:
            pass
