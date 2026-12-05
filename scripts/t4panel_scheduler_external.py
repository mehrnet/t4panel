#!/usr/bin/env python3
"""Conservative guard for the known Botsaz shared scheduler service.

This is a preflight only. It does not fence another scheduler, prove that
already-dispatched work has drained, or protect against later service changes.
"""
import subprocess


UNIT = "botsaz-zone-scheduler.service"


def require_botsaz_absent():
    result = subprocess.run(
        ["/usr/bin/systemctl", "show", UNIT, "--property=LoadState", "--property=ActiveState"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
        timeout=5, check=False, text=True,
    )
    if result.returncode or len(result.stdout) > 4096:
        raise RuntimeError("cannot verify the Botsaz scheduler service")
    fields = {}
    for line in result.stdout.splitlines():
        if "=" not in line:
            raise RuntimeError("invalid Botsaz scheduler service state")
        key, value = line.split("=", 1)
        if key in fields or key not in ("LoadState", "ActiveState"):
            raise RuntimeError("invalid Botsaz scheduler service state")
        fields[key] = value
    if fields != {"LoadState": "not-found", "ActiveState": "inactive"}:
        raise RuntimeError("Botsaz scheduler requires a coordinated per-bot handoff")
