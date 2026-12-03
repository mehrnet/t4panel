#!/usr/bin/env python3
"""Exercise durable update inbox ordering, deduplication and crash recovery."""
import os
from pathlib import Path
import tempfile
from threading import Barrier, Thread

import t4panel_update_store as inbox
from t4panel_update_identity import IdentityError, database_lock

BOT, PEER = '8863203143', '8973044179'


def rejected(callback):
    try:
        callback()
    except (ValueError, inbox.InboxError, IdentityError, OSError):
        return
    raise AssertionError('unsafe update inbox operation was accepted')


def run():
    now = [100]
    with tempfile.TemporaryDirectory(prefix='t4panel-updates-') as name:
        root = Path(name)
        root.chmod(0o755)
        rejected(lambda: inbox.UpdateStore(BOT, root, owner=os.geteuid()))
        inbox.UpdateStore.provision(BOT, root, owner=os.geteuid())
        rejected(lambda: inbox.UpdateStore.provision(BOT, root, owner=os.geteuid()))
        store = inbox.UpdateStore(BOT, root, owner=os.geteuid(), clock=lambda: now[0])
        try:
            rejected(lambda: database_lock(root, BOT, os.geteuid(), exclusive=True))
            assert store.db.execute('PRAGMA journal_mode').fetchone()[0] == 'delete'
            assert store.db.execute('PRAGMA synchronous').fetchone()[0] == 3
            assert store.enqueue({'update_id': 2, 'message': {'text': 'two'}})
            assert store.enqueue({'update_id': 1, 'message': {'text': 'one'}})
            assert not store.enqueue({'message': {'text': 'one'}, 'update_id': 1})
            rejected(lambda: store.enqueue({'update_id': 1, 'message': {'text': 'different'}}))
            queued_bytes = store.db.execute('SELECT payload_bytes FROM inbox_usage').fetchone()[0]
            original_bytes = inbox.MAX_BYTES
            inbox.MAX_BYTES = queued_bytes
            try:
                assert not store.enqueue({'update_id': 1, 'message': {'text': 'one'}})
                rejected(lambda: store.enqueue({'update_id': 3}))
            finally:
                inbox.MAX_BYTES = original_bytes
            assert store.stats() == {'total': 2, 'queued': 2, 'leased': 0}
            earlier_lease, earlier = store.claim(limit=1)
            assert earlier[0][0] == 1 and store.claim(limit=1)[1] == []
            assert store.nack(earlier_lease, [1]) == 1
            lease, rows = store.claim(limit=2, lease_seconds=5)
            assert [row[0] for row in rows] == [1, 2]
            assert [row[1]['message']['text'] for row in rows] == ['one', 'two']
            assert store.stats() == {'total': 2, 'queued': 0, 'leased': 2}
            assert store.ack('0' * 32, [1]) == 0
            assert store.renew('0' * 32, [1]) == 0
            assert store.stats()['total'] == 2
        finally:
            store.close()
        guard = database_lock(root, BOT, os.geteuid(), exclusive=True)
        try:
            rejected(lambda: inbox.UpdateStore(BOT, root, owner=os.geteuid()))
            peer_guard = database_lock(root, PEER, os.geteuid(), exclusive=True)
            os.close(peer_guard)
        finally:
            os.close(guard)
        assert (root / f'updates-{BOT}.sqlite3').stat().st_mode & 0o777 == 0o600

        now[0] = 106
        recovered = inbox.UpdateStore(BOT, root, owner=os.geteuid(), clock=lambda: now[0])
        try:
            retry_lease, retry_rows = recovered.claim(limit=10, lease_seconds=5)
            assert retry_lease != lease and [row[0] for row in retry_rows] == [1, 2]
            assert recovered.ack(lease, [1]) == 0
            assert recovered.nack(retry_lease, [1]) == 1
            assert recovered.stats() == {'total': 2, 'queued': 1, 'leased': 1}
            assert recovered.ack(retry_lease, [2]) == 1
            assert 0 < recovered.db.execute('SELECT payload_bytes FROM inbox_usage').fetchone()[0] < queued_bytes
            assert recovered.stats() == {'total': 1, 'queued': 1, 'leased': 0}
            assert not recovered.enqueue({'update_id': 2, 'message': {'text': 'two'}})
            rejected(lambda: recovered.enqueue({'update_id': 2, 'message': {'text': 'different'}}))
            original_limit = inbox.MAX_ROWS
            inbox.MAX_ROWS = 1
            try:
                assert not recovered.enqueue({'update_id': 1, 'message': {'text': 'one'}})
                rejected(lambda: recovered.enqueue({'update_id': 3}))
            finally:
                inbox.MAX_ROWS = original_limit
            assert recovered.claim(limit=1)[1][0][0] == 1
        finally:
            recovered.close()

        recovered = inbox.UpdateStore(BOT, root, owner=os.geteuid(), clock=lambda: now[0])
        try:
            assert not recovered.enqueue({'update_id': 2, 'message': {'text': 'two'}})
            rejected(lambda: recovered.ack('0' * 32, list(range(101))))
            rejected(lambda: recovered.ack('0' * 32, [9223372036854775808]))
        finally:
            recovered.close()

        rejected(lambda: inbox.UpdateStore(PEER, root / 'missing', owner=os.geteuid()))
        rejected(lambda: inbox.UpdateStore('7654321098', root, owner=os.geteuid()))
        other = root / 'other'
        other.mkdir()
        other.chmod(0o777)
        rejected(lambda: inbox.UpdateStore(BOT, other, owner=os.geteuid()))
        other.chmod(0o700)
        (other / f'updates-{BOT}.seal').write_bytes((root / f'updates-{BOT}.seal').read_bytes())
        (other / f'updates-{BOT}.seal').chmod(0o600)
        target = other / 'target'
        target.write_text('untouched')
        (other / f'updates-{BOT}.sqlite3').symlink_to(target)
        rejected(lambda: inbox.UpdateStore(BOT, other, owner=os.geteuid()))
        assert target.read_text() == 'untouched'

        barrier = Barrier(3)
        results = []
        inbox.UpdateStore.provision(PEER, root, owner=os.geteuid())

        def duplicate_delivery():
            local = inbox.UpdateStore(PEER, root, owner=os.geteuid())
            try:
                barrier.wait()
                results.append(local.enqueue({'update_id': 77, 'message': {'text': 'same'}}))
            finally:
                local.close()

        threads = [Thread(target=duplicate_delivery) for _ in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join()
        assert sorted(results) == [False, True]
        peer = inbox.UpdateStore(PEER, root, owner=os.geteuid())
        try:
            assert peer.stats()['total'] == 1
            peer.clock = lambda: now[0]
            peer_lease, rows = peer.claim(lease_seconds=5)
            assert rows[0][0] == 77
            now[0] = 110
            assert peer.renew(peer_lease, [77], lease_seconds=10) == 1
            now[0] = 112
            assert peer.claim()[1] == []
            now[0] = 121
            assert peer.renew(peer_lease, [77]) == 0
            delivery_lease, delivery_rows = peer.claim()
            assert delivery_rows[0][0] == 77
            assert peer.mark_started(delivery_lease, 77)
            assert not peer.mark_started(delivery_lease, 77)
            now[0] = 182
            assert peer.claim()[1] == []
            assert peer.uncertain() == [{'updateId': 77, 'startedAt': 121}]
            assert not peer.enqueue({'update_id': 77, 'message': {'text': 'same'}})
            assert peer.nack(delivery_lease, [77]) == 1
            assert peer.uncertain() == []
            final_lease, final_rows = peer.claim()
            assert final_rows[0][0] == 77
            assert peer.mark_started(final_lease, 77)
            assert peer.ack(final_lease, [77]) == 1
            assert peer.uncertain() == []
        finally:
            peer.close()
        database = root / f'updates-{BOT}.sqlite3'
        saved = root / 'saved.sqlite3'
        database.rename(saved)
        rejected(lambda: inbox.UpdateStore(BOT, root, owner=os.geteuid()))
        assert not database.exists()
        database.write_bytes(b'')
        database.chmod(0o600)
        rejected(lambda: inbox.UpdateStore(BOT, root, owner=os.geteuid()))
        database.unlink()
        saved.rename(database)
        restored = inbox.UpdateStore(BOT, root, owner=os.geteuid())
        restored.close()
        seal = root / f'updates-{BOT}.seal'
        original_seal = seal.read_bytes()
        seal.write_bytes(b'0' * 64 + b'\n')
        rejected(lambda: inbox.UpdateStore(BOT, root, owner=os.geteuid()))
        seal.write_bytes(original_seal)
        seal.unlink()
        rejected(lambda: inbox.UpdateStore(BOT, root, owner=os.geteuid()))
        rejected(lambda: inbox.UpdateStore.provision(BOT, root, owner=os.geteuid()))
    print('durable update inbox ordering, dedupe, lease recovery and peer isolation passed')


if __name__ == '__main__':
    run()
