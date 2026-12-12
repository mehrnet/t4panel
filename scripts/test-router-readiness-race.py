#!/usr/bin/env python3
"""Exercise coalesced router applies and readiness rollback without systemd."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile

SOURCE = Path(__file__).with_name("public-router-readiness.py")
SPEC = importlib.util.spec_from_file_location("readiness", SOURCE)
readiness = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(readiness)
BOT = "8863203143"


def main():
    with tempfile.TemporaryDirectory(prefix="t4panel-router-race-") as temporary:
        root = Path(temporary)
        ready = root / "ready"
        ready.mkdir(mode=0o700)
        status = root / "applied.json"
        config = {"readyRoot": str(ready), "appliedPath": str(status)}
        marker = ready / f"{BOT}-public-ready"
        readiness.verify_runtime = lambda config, bot: None

        def publish(enabled):
            status.write_text(json.dumps({"schema": 1, "policies": {BOT: "rev"} if enabled else {}}))
            status.chmod(0o600)

        def coalesced(expected):
            count = 0
            def apply():
                nonlocal count
                count += 1
                publish(not expected if count == 1 else expected)
            return apply, lambda: count

        publish(False)
        apply, count = coalesced(True)
        readiness.set_readiness("enable", BOT, config, apply)
        assert marker.exists() and count() == 2 and readiness.applied_state(config, BOT)
        assert marker.stat().st_mode & 0o777 == 0o644
        marker.chmod(0o600)
        readiness.set_readiness("enable", BOT, config, lambda: publish(True))
        assert marker.stat().st_mode & 0o777 == 0o644
        apply, count = coalesced(False)
        readiness.set_readiness("disable", BOT, config, apply)
        assert not marker.exists() and count() == 2 and not readiness.applied_state(config, BOT)

        attempts = 0
        def fail_once():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("injected apply failure")
            publish(False)
        try:
            readiness.set_readiness("enable", BOT, config, fail_once)
        except RuntimeError as error:
            assert "injected apply failure" in str(error)
        else:
            raise AssertionError("failed apply was accepted")
        assert attempts == 2 and not marker.exists() and not readiness.applied_state(config, BOT)
    print("coalesced router apply and confirmed rollback passed")


if __name__ == "__main__":
    os.umask(0o077)
    main()
