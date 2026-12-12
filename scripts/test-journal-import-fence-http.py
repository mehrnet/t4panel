#!/usr/bin/env python3
"""Exercise bot-scoped import barriers with a real agent and disposable database."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from t4panel_session_transfer_capability import verify as capability


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


LIVE = load('import_fence_live', 'test-live-recovery-systemd.py')
FIXTURE, TRACKED = LIVE.FIXTURE, LIVE.TRACKED
BOT, PEER = LIVE.BOT, LIVE.PEER


def denied(base, bot, operation, token):
    for suffix in ('/history', '/' + operation):
        code, body = TRACKED.call(base, 'GET', bot, suffix, token)
        TRACKED.worktrees.expect(code, 503, body)
    code, body = TRACKED.call(base, 'POST', bot, '', token,
        {'operationId': operation, 'sql': 'UPDATE items SET value=value WHERE id=1', 'confirmWrite': True})
    TRACKED.worktrees.expect(code, 503, body)


def exercise(root, base, pid):
    operation, token = 'a' * 32, TRACKED.grant(BOT)
    code, body = TRACKED.submit(base, token, operation, 'UPDATE items SET value=value WHERE id=1')
    TRACKED.worktrees.expect(code, 202, body)
    TRACKED.await_status(base, operation, token, 'completed')
    path = '/v1/capabilities/journal-import-fence'
    code, body = TRACKED.worktrees.call(base, 'GET', path, TRACKED.TOKEN)
    TRACKED.worktrees.expect(code, 200, body)
    assert json.loads(body) == {'version': 1, 'botJournalImportFence': True}
    assert TRACKED.worktrees.call(base, 'GET', path, 'invalid')[0] == 401
    capability(pid, 'journal')
    marker = root / 'journal' / ('.import-pending-' + BOT)
    marker.write_bytes(b'synthetic interrupted import')
    marker.chmod(0o600)
    denied(base, BOT, operation, token)
    LIVE.peer_write(base)
    FIXTURE.command('restart', FIXTURE.UNIT)
    FIXTURE.wait_ready(int(base.rsplit(':', 1)[1]))
    denied(base, BOT, operation, token)
    assert TRACKED.read(base, PEER, 'c' * 32, TRACKED.grant(PEER))['status'] == 'completed'
    marker.unlink()
    marker.symlink_to('missing')
    denied(base, BOT, operation, token)
    marker.unlink()
    assert TRACKED.read(base, BOT, operation, token)['status'] == 'completed'


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4-bot-import-fence-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        FIXTURE.WRITES.journal(root / 'journal')
        FIXTURE.fences(root / 'fences')
        database, socket, _client = TRACKED.fixture.start_database(root)
        try:
            with FIXTURE.agent(root, binary, socket) as (base, pid):
                exercise(root, base, pid)
        finally:
            database.terminate()
            database.wait(timeout=15)
    print('bot import barrier denied only the selected journal across restart')


if __name__ == '__main__':
    main()
