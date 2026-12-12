"""Synthetic MariaDB helpers for coordinated recovery rehearsals."""
from contextlib import contextmanager
import subprocess
import time

import t4panel_database_credential_sql as dbsql
import t4panel_backup_read_lock as dbread


def account_fixture(root, socket, bot, *, registered_panel=False, registered_runtime=False):
    state = root / 'database-account-fence'
    state.mkdir(mode=0o700)
    accounts = [{'purpose': purpose, 'username': 't4' + bot + suffix + 'a' * 12, 'password': password * 64}
                for purpose, suffix, password in (('panel', 'p', 'a'), ('runtime', 'r', 'b'))]
    if registered_panel:
        accounts[0]['username'] = 'legacy_panel_account'
    if registered_runtime:
        accounts[1]['username'] = 'legacy_runtime_account'
    for row in accounts:
        dbsql.create(socket, 'fence_test', row['username'], row['password'])
    return {'socket': socket, 'accounts': accounts, 'journalRoot': state}


@contextmanager
def observe_lock(original, observed, *args, **kwargs):
    with original(*args, **kwargs) as value:
        observed.append(value)
        yield value


def start_writer(account_fence):
    writer = subprocess.Popen(dbread.client(account_fence['socket']) +
        ['-e', "UPDATE fence_test.items SET value='after-capture' WHERE id=1"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(.3)
    if writer.poll() is not None:
        raise AssertionError('external database writer escaped the table read lock')
    return writer
