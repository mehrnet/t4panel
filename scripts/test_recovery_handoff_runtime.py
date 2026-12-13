"""Activate and drain only the synthetic PHP identities in the two-zone rehearsal."""
from contextlib import contextmanager, closing
import os
from pathlib import Path
import pwd
import shutil
import signal
import subprocess
import time

from t4panel_lifecycle import Manager
from t4panel_update_dispatch import dispatch_one
from t4panel_update_fastcgi import post
from t4panel_update_intake import set_paused
from t4panel_update_resolution import resolve
from t4panel_update_restore import restore
from t4panel_update_store import UpdateStore

import importlib.util
spec = importlib.util.spec_from_file_location('fixture_php', Path(__file__).with_name('test-backup-zone-runtime.py'))
php = importlib.util.module_from_spec(spec)
spec.loader.exec_module(php)
BOT = php.BOT
TREE = Path('/t4panel') / BOT
SOCKETS = Path('/run')


class Route:
    """The isolated fixture controls PHP directly, without a public router."""
    def __init__(self):
        self.open = False

    def enabled(self, bot):
        assert bot == BOT
        return self.open

    def set(self, action, bot):
        assert bot == BOT
        self.open = action == 'enable'


def install_tree(tree):
    shutil.copytree(tree, TREE, symlinks=True)
    tenant = pwd.getpwnam(php.cron.ACCOUNT)
    for path in [TREE, *TREE.rglob('*')]:
        os.chown(path, tenant.pw_uid, tenant.pw_gid, follow_symlinks=False)


@contextmanager
def runtime(root, socket, tree, client):
    root.parent.chmod(0o711)
    root.chmod(0o711)
    install_tree(tree)
    php.cron.prepare_runtime(socket)
    php.cron.prepare_version()
    php.cron.prepare_guards()
    manager = Manager(Route())
    manager.stop(BOT, 2)
    socket_dir = SOCKETS / ('t4panel-' + BOT)
    socket_dir.mkdir(mode=0o755)
    grant(client)
    process = php.pool(root, socket_dir, socket)
    try:
        yield manager
    finally:
        process.terminate()
        process.wait(timeout=10)


def grant(client):
    subprocess.run(client + ['-e', "CREATE USER 'recovery'@'localhost' IDENTIFIED BY 'fixture'; "
                             "GRANT SELECT, INSERT ON source_db.items TO 'recovery'@'localhost'"], check=True)


def stopped(manager):
    assert manager.state(BOT)['state'] == 'stopped'
    assert post(BOT, TREE.parent, SOCKETS, 'runtime.php', {'update_id': 88}, timeout=5) == 503
    php.cron.runner(75)


def events(client):
    sql = 'SELECT id,label FROM items WHERE id>2 ORDER BY id'
    return subprocess.check_output(client + ['-BN', 'source_db', '-e', sql]).decode().splitlines()


def run_dispatch(store, manager, deliver=post):
    return dispatch_one(store, tree_root=TREE.parent, socket_root=SOCKETS, script='runtime.php',
                        host='localhost', secret_token=None, timeout=5, deliver=deliver,
                        can_run=lambda bot: manager.state(bot)['state'] == 'running')


def commit_then_interrupt(inbox, manager):
    child = os.fork()
    if child == 0:
        try:
            def deliver(*args, **kwargs):
                assert post(*args, **kwargs) == 200
                os.kill(os.getpid(), signal.SIGKILL)
            with closing(UpdateStore(BOT, inbox)) as store:
                run_dispatch(store, manager, deliver)
        finally:
            os._exit(1)
    _, status = os.waitpid(child, 0)
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL


def exercise_target(manager, snapshot, inbox, client):
    inbox.mkdir(mode=0o700)
    set_paused(BOT, inbox, True)
    restore(BOT, snapshot, inbox, manager)
    with closing(UpdateStore(BOT, inbox)) as store:
        assert [row['updateId'] for row in store.uncertain()] == [10]
        manager.start(BOT, 2)
        assert run_dispatch(store, manager)['state'] == 'blocked_uncertain' and events(client) == []
        manager.stop(BOT, 2)
        # The fixture injected attempt 10 without ever calling its handler.
        resolve(store, manager, 10, 'retry')
    manager.start(BOT, 2)
    set_paused(BOT, inbox, False)
    with closing(UpdateStore(BOT, inbox)) as store:
        assert run_dispatch(store, manager) == {'state': 'succeeded', 'updateId': 10}
    commit_then_interrupt(inbox, manager)
    assert events(client) == ['10\twebhook', '11\twebhook']
    # Cross the lease deadline without waiting 35 seconds in CI.
    with closing(UpdateStore(BOT, inbox, clock=lambda: int(time.time()) + 120)) as store:
        assert run_dispatch(store, manager)['state'] == 'blocked_uncertain'
        assert [row['updateId'] for row in store.uncertain()] == [11]
        php.cron.runner(0)
        manager.stop(BOT, 2)
        set_paused(BOT, inbox, True)
        resolve(store, manager, 11, 'acknowledge')
        assert not store.enqueue({'update_id': 11}) and store.stats()['total'] == 0
    stopped(manager)
    assert events(client) == ['10\twebhook', '11\twebhook', '99\tscheduled']
