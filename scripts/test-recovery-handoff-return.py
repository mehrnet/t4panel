"""Rehearse returning authority using a new capture of the stopped target."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import time

import test_recovery_handoff_runtime as runtime
from t4panel_update_snapshot import export
from t4panel_update_restore import restore
from t4panel_update_store import UpdateStore
from t4panel_update_intake import set_paused
import importlib.util

spec = importlib.util.spec_from_file_location('handoff_target', Path(__file__).with_name('test-recovery-closed-zone-target.py'))
target = importlib.util.module_from_spec(spec)
spec.loader.exec_module(target)
source, db, pair, token = target.SOURCE, target.DB, target.PAIR, target.TOKEN
bot = pair.BOT
reverse = (bot, pair.TARGET, pair.SOURCE, pair.EPOCH + 1, 'd' * 32, pair.KEY)
credentials = Path('/reverse')
target_events = ['10\twebhook', '11\twebhook', '99\tscheduled']


def directory(path):
    path.mkdir(mode=0o700)
    return path


def sql_client(socket):
    return ['mariadb', '--no-defaults', f'--socket={socket}', '-uroot']


def recapture(root, manager, inbox, state, journal, socket):
    closed = directory(root / 'reverse-set')
    data = directory(closed / 'source')
    config = root / 'reverse.cnf'
    config.write_text(f'[client]\nuser=root\nsocket={socket}\n')
    config.chmod(0o600)
    source.BASE.capture.capture(*reverse[:-1], '/credentials/backup.key', journal, pair.WRITES.UID,
                                runtime.TREE, 'source_db', config, data / 'recovery')
    with closing(UpdateStore(bot, inbox)) as store:
        Path(export(store, manager, data)['path']).rename(data / 'inbox')
    source._write(data / 'set.json', source.inbox_receipt(data, *reverse))
    telegram = directory(closed / 'telegram')
    state_root = directory(root / 'reverse-state')
    shutil.copytree(state, state_root / token)
    (state_root / token / 'td.binlog').write_bytes(b'synthetic post-cutover state')
    saved = source.capture_telegram(bot, token, reverse[4], pair.KEY, state_root, telegram,
                                    service_uid=0, service_gid=0)
    source._write(closed / 'session.json', source.sessions.encoded(source.sessions.build(*reverse, 123, 457)))
    source._write(closed / 'closed.json', source.closed_receipt(closed, *reverse, saved['tag']))
    assert source.verify(closed, *reverse, token)['verified']
    return closed


def run_target(root, mapped, state, journal, socket, config, address, pin):
    client = sql_client(socket)
    inbox = root / 'active-inbox'
    with runtime.runtime(root, socket, mapped / 'tree', client) as manager:
        runtime.stopped(manager)
        runtime.exercise_target(manager, mapped / 'inbox', inbox, client)
        closed = recapture(root, manager, inbox, state, journal, socket)
        source.send(closed, config, address, pin, reverse, credentials)
        # The runner signals only after the returned webhook and cron both succeed.
        deadline = time.monotonic() + 90
        while not Path('/run/return-verified').exists():
            if time.monotonic() >= deadline:
                raise TimeoutError('return zone did not confirm resumption')
            time.sleep(.2)
        runtime.stopped(manager)
        assert runtime.events(client) == target_events


def restore_data(root, package, client):
    mapped = package / 'workspace' / f'mapped-recovery-{bot}-{reverse[4]}'
    tree = mapped / 'tree'
    git = ['git', '-c', f'safe.directory={tree}', '-C', str(tree)]
    db.command(git + ['fsck', '--full'])
    assert db.command(git + ['rev-parse', 'HEAD']).stdout == (tree / 'expected-head').read_bytes()
    assert (tree / 'config.php').read_text() == 'modified private config\n'
    assert (tree / 'secret.txt').read_text() == 'untracked private file\n'
    assert (tree / 'effects.log').read_text().splitlines() == [s.replace('\t', ' ') for s in target_events]
    db.command(client + ['-e', 'CREATE DATABASE source_db CHARACTER SET utf8mb4'])
    db.command(client + ['source_db'], input=(mapped / 'database.sql').read_bytes())
    assert runtime.events(client) == target_events
    tag = json.loads((package / 'complete.json').read_bytes())['telegramTag']
    archive = package / 'telegram' / f'telegram-state-{bot}-{reverse[4]}.tar.gz'
    staged = directory(root / 'returned-state') / f'telegram-state-{bot}-{reverse[4]}'
    target.restore_staged(bot, token, reverse[4], pair.KEY, tag, archive, staged)
    assert (staged / 'tree' / 'td.binlog').read_bytes() == b'synthetic post-cutover state'
    session = json.loads((package / 'session.json').read_bytes())
    assert (session['cutoff'], session['latestIssued']) == (123, 457)
    journal = pair.WRITES.journal(root / 'returned-journal')
    imported = target.writes.import_journal(journal, pair.WRITES.UID, (mapped / 'journal.json').read_bytes(), *reverse)
    assert imported['imported'] == 2
    return mapped


def resume(root, config, pin, manager, old_client):
    incoming = directory(root / 'return-incoming')
    target.receive(incoming, config, pin, reverse, credentials)
    captured = incoming / f'closed-recovery-{bot}-{reverse[4]}'
    package = target.prepare(root, captured, config, reverse, tenant_owned=True)
    runtime.stopped(manager)
    assert runtime.events(old_client) == []
    server, socket = db.start_server(root, 'returned')
    try:
        client = sql_client(socket)
        mapped = restore_data(root, package, client)
        runtime.grant(client)
        runtime.TREE.rename(runtime.TREE.with_name('before-cutover'))
        runtime.install_tree(mapped / 'tree')
        link = Path('/run/mysqld/mysqld.sock')
        link.unlink()
        link.symlink_to(socket)
        inbox = directory(root / 'returned-inbox')
        set_paused(bot, inbox, True)
        restore(bot, mapped / 'inbox', inbox, manager)
        manager.start(bot, 2)
        set_paused(bot, inbox, False)
        with closing(UpdateStore(bot, inbox)) as store:
            for update in (5, 10, 11):
                assert not store.enqueue({'update_id': update})
            assert runtime.run_dispatch(store, manager)['state'] == 'idle'
            assert store.enqueue({'update_id': 12})
            assert runtime.run_dispatch(store, manager) == {'state': 'succeeded', 'updateId': 12}
        runtime.php.cron.runner(0)
        assert runtime.events(client) == [*target_events[:2], '12\twebhook', target_events[2], '100\tscheduled']
        assert runtime.events(old_client) == []
    finally:
        db.stop_server(server)
