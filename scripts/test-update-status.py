#!/usr/bin/env python3
"""Check bot-scoped update status freshness and exact inbox counts."""
import importlib.util
import os
from pathlib import Path
import tempfile

from t4panel_update_admin import execute
from t4panel_update_status import observe, publish
from t4panel_update_store import UpdateStore

BOT, PEER = '8863203143', '8973044179'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-update-status-') as name:
        root = Path(name)
        manager, _readiness, _runtime, _locks = FIXTURE.fixture(root)
        inbox, status = root / 'inbox', root / 'status'
        inbox.mkdir(mode=0o700)
        status.mkdir(mode=0o700)
        UpdateStore.provision(BOT, inbox, owner=os.geteuid())
        store = UpdateStore(BOT, inbox, owner=os.geteuid(), clock=lambda: 100)
        try:
            store.enqueue({'update_id': 9})
            lease, _rows = store.claim(limit=1)
            assert store.mark_started(lease, 9) and store.mark_uncertain(lease, 9)
        finally:
            store.close()
        assert observe(status, BOT, owner=os.geteuid())['state'] == 'unknown'
        publish(status, BOT, 'blocked_uncertain', owner=os.geteuid())
        result = execute(BOT, 'status', manager, root=inbox, status_root=status)
        assert result['inbox'] == {'total': 1, 'queued': 0, 'leased': 1, 'uncertain': 1,
                                   'unverifiedReceipts': 0, 'legacyFallbacks': 0}
        assert result['worker']['state'] == 'blocked_uncertain'
        assert observe(status, PEER, owner=os.geteuid())['state'] == 'unknown'
        publish(status, BOT, 'idle', owner=os.geteuid(), clock=lambda: 100)
        assert observe(status, BOT, owner=os.geteuid(), clock=lambda: 100) == {'state': 'idle', 'updatedAt': 100}
        publish(status, BOT, 'idle', owner=os.geteuid(), clock=lambda: 100,
                timing={'durationMs': 42, 'completedAt': 99})
        assert observe(status, BOT, owner=os.geteuid(), clock=lambda: 100) == {
            'state': 'idle', 'updatedAt': 100, 'lastSuccessMs': 42, 'lastSuccessAt': 99}
        assert observe(status, PEER, owner=os.geteuid(), clock=lambda: 100)['state'] == 'unknown'
        assert observe(status, BOT, owner=os.geteuid(), clock=lambda: 161)['state'] == 'unknown'
        path = status / (BOT + '.json')
        path.write_text('{"schema":2,"botId":"' + BOT + '","state":"idle","updatedAt":100,'
                        '"lastSuccessMs":-1,"lastSuccessAt":99}')
        assert observe(status, BOT, owner=os.geteuid(), clock=lambda: 100)['state'] == 'unknown'
        publish(status, BOT, 'idle', owner=os.geteuid(), clock=lambda: 100,
                timing={'durationMs': 0, 'completedAt': 101})
        assert observe(status, BOT, owner=os.geteuid(), clock=lambda: 100) == {'state': 'idle', 'updatedAt': 100}
        path.chmod(0o644)
        assert observe(status, BOT, owner=os.geteuid(), clock=lambda: 100)['state'] == 'unknown'
        path.unlink()
        path.symlink_to(inbox / f'updates-{BOT}.sqlite3')
        assert observe(status, BOT, owner=os.geteuid())['state'] == 'unknown'
    print('update status freshness, bot scope and exact inbox counts passed')


if __name__ == '__main__':
    run()
