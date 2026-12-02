#!/usr/bin/env python3
"""Exercise crash-safe handoff decisions without a Telegram connection."""
from pathlib import Path
import tempfile
from unittest.mock import patch

import t4panel_webhook_handoff as handoff
import t4panel_webhook_journal as journal
from t4panel_local_webhook import WebhookUnknown

BOT = '8863203143'
PEER = '8973044179'
TARGET = 'http://127.0.0.1:8080/webhook'


class FakeClient:
    _host, _port, _token = '127.0.0.1', 48081, BOT + ':' + 'A' * 24

    def __init__(self):
        self.url = ''
        self.calls = []
        self.fail_after_apply = False

    def info(self):
        return {'url': self.url, 'pending_update_count': 2}

    def set(self, target, **kwargs):
        self.calls.append(('set', kwargs))
        self.url = target
        if self.fail_after_apply:
            raise WebhookUnknown('unknown')

    def delete(self):
        self.calls.append(('delete', {}))
        self.url = ''
        if self.fail_after_apply:
            raise WebhookUnknown('unknown')


def pending(callback):
    try:
        callback()
    except (handoff.HandoffPending, WebhookUnknown):
        return
    raise AssertionError('unsafe webhook handoff completed')


def journal_failure_boundaries(root):
    original = journal.write
    for phase in ('mutating', 'confirmed'):
        state_root = root / ('failure-' + phase)
        state_root.mkdir(mode=0o755)
        client = FakeClient()

        def fail_write(bot, data, path):
            if data['phase'] == phase:
                raise OSError('injected journal write failure')
            original(bot, data, path)

        with patch.object(handoff.config, 'load', return_value=(client, TARGET, None, None)):
            with patch.object(journal, 'write', side_effect=fail_write):
                try:
                    handoff.run(BOT, 'attach', state_root)
                except OSError:
                    pass
                else:
                    raise AssertionError('journal failure was hidden')
            saved = journal.read(BOT, state_root)
            if phase == 'mutating':
                assert saved['phase'] == 'prepared' and not client.calls
                assert handoff.run(BOT, 'attach', state_root)['phase'] == 'confirmed'
                assert len(client.calls) == 1
            else:
                assert saved['phase'] == 'mutating' and len(client.calls) == 1
                pending(lambda: handoff.run(BOT, 'attach', state_root))
                assert len(client.calls) == 1


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-handoff-') as name:
        root = Path(name)
        root.chmod(0o755)
        client = FakeClient()
        with patch.object(handoff.config, 'load', return_value=(client, TARGET, None, ['message'])):
            try:
                handoff.run('7654321098', 'attach', root)
            except ValueError:
                pass
            else:
                raise AssertionError('unapproved bot webhook mutation was accepted')
            assert not client.calls
            client.fail_after_apply = True
            pending(lambda: handoff.run(BOT, 'attach', root))
            assert journal.read(BOT, root)['phase'] == 'mutating'
            assert len(client.calls) == 1
            client.fail_after_apply = False
            pending(lambda: handoff.run(BOT, 'attach', root))
            assert len(client.calls) == 1, 'uncertain mutation was repeated'
            pending(lambda: handoff.run(BOT, 'withdraw', root))
            assert journal.read(PEER, root) is None
        with patch.object(handoff.config, 'load', return_value=(client, TARGET, 'new-secret', ['message'])):
            pending(lambda: handoff.run(BOT, 'attach', root))
            assert len(client.calls) == 1, 'configuration change must not repeat a mutation'
        peer = FakeClient()
        peer.url = TARGET
        with patch.object(handoff.config, 'load', return_value=(peer, TARGET, None, None)):
            result = handoff.run(PEER, 'withdraw', root)
            assert result['phase'] == 'confirmed' and peer.calls == [('delete', {})]
            assert handoff.run(PEER, 'withdraw', root)['phase'] == 'confirmed'
            assert len(peer.calls) == 1
            assert handoff.run(PEER, 'attach', root)['phase'] == 'confirmed'
            assert len(peer.calls) == 2 and peer.calls[-1][0] == 'set'
            peer.url = 'http://127.0.0.1:9000/other'
            pending(lambda: handoff.run(PEER, 'attach', root))
            assert len(peer.calls) == 2
        journal_failure_boundaries(root)
    print('isolated webhook handoff does not repeat uncertain mutations')


if __name__ == '__main__':
    run()
