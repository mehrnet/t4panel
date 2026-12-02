#!/usr/bin/env python3
"""Exercise durable webhook transition records on isolated files."""
import json
from pathlib import Path
import tempfile

import t4panel_webhook_journal as journal

BOT = '8863203143'
PEER = '8973044179'


def rejected(callback):
    try:
        callback()
    except (ValueError, OSError):
        return
    raise AssertionError('unsafe journal accepted')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-webhook-journal-') as name:
        root = Path(name)
        root.chmod(0o755)
        state = {'schema': 1, 'botId': BOT, 'action': 'withdraw', 'phase': 'prepared',
                 'operationId': 'a' * 32, 'configTag': 'b' * 64}
        with journal.lock(BOT, root):
            rejected(lambda: nested_lock(BOT, root))
            journal.write(BOT, state, root)
            assert journal.read(BOT, root) == state
            with journal.lock(PEER, root):
                assert journal.read(PEER, root) is None
            state['phase'] = 'mutating'
            journal.write(BOT, state, root)
        assert journal.read(BOT, root)['phase'] == 'mutating'
        invalid = dict(state, phase='prepared')
        rejected(lambda: journal.write(BOT, invalid, root))
        invalid = dict(state, operationId='c' * 32, phase='prepared', action='attach')
        rejected(lambda: journal.write(BOT, invalid, root))
        assert journal.read(BOT, root)['phase'] == 'mutating'
        path = root / f'webhook-{BOT}.json'
        assert path.stat().st_mode & 0o777 == 0o600
        rejected(lambda: journal.write(PEER, state, root))
        path.chmod(0o644)
        rejected(lambda: journal.read(BOT, root))
        rejected(lambda: journal.write(BOT, state, root))
        path.chmod(0o600)
        path.write_text('{"schema":1,"phase":"mutating","phase":"prepared"}')
        rejected(lambda: journal.read(BOT, root))
        rejected(lambda: journal.write(BOT, state, root))
        path.unlink()
        target = root / 'target'
        target.write_text(json.dumps(state))
        path.symlink_to(target)
        rejected(lambda: journal.read(BOT, root))
        rejected(lambda: journal.write(BOT, state, root))
    print('webhook journal persistence and bot isolation passed')


def nested_lock(bot, root):
    with journal.lock(bot, root):
        pass


if __name__ == '__main__':
    run()
