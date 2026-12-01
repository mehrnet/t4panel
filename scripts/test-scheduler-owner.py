#!/usr/bin/env python3
"""Check durable bot-scoped scheduler ownership records in an isolated tree."""
import json
from pathlib import Path
import tempfile

import t4panel_scheduler_owner as ownership


BOT = "8863203143"
PEER = "8973044179"


def run():
    with tempfile.TemporaryDirectory(prefix="t4panel-owner-") as temporary:
        root = Path(temporary) / "state"
        root.mkdir(mode=0o755)
        assert ownership.owner_for(BOT, root) is None
        for owner in ("legacy", "transition", "shared"):
            ownership.write_owner(BOT, owner, root)
            assert ownership.owner_for(BOT, root) == owner
            assert ownership.owner_for(PEER, root) is None
        path = root / f"scheduler-owner-{BOT}.json"
        assert path.stat().st_mode & 0o777 == 0o644
        assert json.loads(path.read_text())["owner"] == "shared"
        path.write_text("invalid")
        try:
            ownership.write_owner(BOT, "legacy", root)
        except ValueError:
            pass
        else:
            raise AssertionError("unsafe ownership record was replaced")
        assert path.read_text() == "invalid"
        path.unlink()
        path.symlink_to(root / "target")
        try:
            ownership.write_owner(BOT, "legacy", root)
        except OSError:
            pass
        else:
            raise AssertionError("symlink ownership record was accepted")


if __name__ == "__main__":
    run()
    print("atomic scheduler ownership records and unsafe file rejection passed")
