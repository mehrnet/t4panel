#!/usr/bin/env python3
"""Exercise atomic scheduler roster updates with isolated temporary paths."""
import json
import os
from pathlib import Path
import threading
import tempfile

import t4panel_scheduler_roster as scheduler_roster


BOTS = ("8863203143", "8973044179")


def run():
    with tempfile.TemporaryDirectory(prefix="t4panel-roster-") as temporary:
        root = Path(temporary)
        config = root / "etc" / "t4panel-scheduler"
        state = root / "var" / "lib" / "t4panel-lifecycle"
        config.mkdir(parents=True, mode=0o750)
        state.mkdir(parents=True, mode=0o755)
        config.chmod(0o750)
        state.chmod(0o755)
        roster = scheduler_roster.Roster(
            config / "bots.json", state / "scheduler-roster.lock",
            root_uid=os.geteuid(), root_gid=os.getegid())
        assert roster.read(missing_ok=True) == []
        failures = []

        def enable(bot):
            try:
                roster.set_enabled(bot, True)
            except Exception as error:
                failures.append(error)

        writers = [threading.Thread(target=enable, args=(bot,)) for bot in BOTS]
        for writer in writers:
            writer.start()
        for writer in writers:
            writer.join()
        assert not failures
        assert roster.read() == list(BOTS)
        first_revision = roster.revision(BOTS[0])
        peer_revision = roster.revision(BOTS[1])
        assert len(first_revision) == 32 and len(peer_revision) == 32
        metadata = (config / "bots.json").stat()
        assert metadata.st_uid == os.geteuid()
        assert metadata.st_gid == os.getegid()
        assert metadata.st_mode & 0o777 == 0o644
        assert roster.set_enabled(BOTS[0], False) == [BOTS[1]]
        assert roster.enabled(BOTS[0]) is False
        assert roster.enabled(BOTS[1]) is True
        assert roster.revision(BOTS[0]) != first_revision
        assert roster.revision(BOTS[1]) == peer_revision
        disabled_revision = roster.revision(BOTS[0])
        assert roster.set_enabled(BOTS[0], False) == [BOTS[1]]
        assert roster.revision(BOTS[0]) == disabled_revision
        assert roster.retire_revision(BOTS[0], "0" * 32) is False
        assert roster.revision(BOTS[0]) == disabled_revision
        assert roster.retire_revision(BOTS[0], disabled_revision) is True
        assert roster.revision(BOTS[0]) is None
        assert roster.revision(BOTS[1]) == peer_revision
        roster.set_enabled(BOTS[0], False)
        retry_revision = roster.revision(BOTS[0])
        assert retry_revision is not None and retry_revision != disabled_revision
        assert roster.enabled(BOTS[0]) is False
        assert roster.retire_revision(BOTS[0], retry_revision) is True
        roster.set_enabled(BOTS[0], True)
        assert roster.retire_revision(BOTS[0], roster.revision(BOTS[0])) is False

        path = config / "bots.json"
        bots = [str(10_000_000_000_000_000_000 + i)
                for i in range(scheduler_roster.MAX_BOTS - 1)] + [BOTS[0]]
        revisions = {bot: "a" * 32 for bot in bots}
        roster._write(bots, revisions)
        assert 64 * 1024 < path.stat().st_size <= scheduler_roster.MAX_BYTES
        assert len(roster.read()) == scheduler_roster.MAX_BOTS
        revisions.pop(bots[0])
        revisions["7654321098"] = "b" * 32
        try:
            roster._write(bots, revisions)
        except ValueError as error:
            assert "tracked tenant limit" in str(error)
        else:
            raise AssertionError("scheduler accepted too many enabled and retiring bots")
        assert len(roster.read()) == scheduler_roster.MAX_BOTS
        valid_content = path.read_text()
        path.write_text(json.dumps({"schema": 1, "botIds": bots, "revisions": revisions}))
        try:
            roster.read()
        except ValueError:
            pass
        else:
            raise AssertionError("scheduler parsed too many enabled and retiring bots")
        path.write_text(valid_content)
        assert len(roster.set_enabled(BOTS[0], False)) == scheduler_roster.MAX_BOTS - 1
        assert len(roster.set_enabled(BOTS[0], True)) == scheduler_roster.MAX_BOTS
        assert roster.revision(bots[0]) == "a" * 32

        path.write_text('{"schema":1,"botIds":["8863203143","8863203143"]}')
        path.chmod(0o644)
        try:
            roster.read()
        except ValueError:
            pass
        else:
            raise AssertionError("duplicate bot IDs were accepted")

        path.write_text(json.dumps({"schema": 1, "botIds": ["8863203143"]}))
        path.chmod(0o644)
        assert roster.revision(BOTS[0]) is None
        roster.set_enabled(BOTS[0], True)
        assert roster.revision(BOTS[0]) is not None
        path.chmod(0o664)
        try:
            roster.read()
        except ValueError:
            pass
        else:
            raise AssertionError("group-writable roster was accepted")

        path.unlink()
        target = config / "target.json"
        target.write_text('{"schema":1,"botIds":[]}')
        target.chmod(0o644)
        path.symlink_to(target)
        try:
            roster.read()
        except OSError:
            pass
        else:
            raise AssertionError("symlink roster was accepted")

        for bot, enabled in (("7654321098", True), (BOTS[0], 1)):
            try:
                roster.set_enabled(bot, enabled)
            except ValueError:
                pass
            else:
                raise AssertionError("invalid scheduler roster update was accepted")


if __name__ == "__main__":
    run()
    print("atomic scheduler roster updates, safe reads and peer preservation passed")
