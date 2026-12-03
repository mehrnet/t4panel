#!/usr/bin/env python3
"""Verify staged Bot API state permissions with disposable service identities."""
import os
from pathlib import Path
import pwd
import subprocess
import tempfile

from t4panel_telegram_state_snapshot import capture, restore_staged

BOT = '8863203143'
TOKEN = BOT + ':' + 'A' * 24
OPERATION, KEY = 'a' * 32, b'k' * 32


def cat_as(user, path):
    return subprocess.run(['runuser', '-u', user, '--', 'cat', str(path)],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)


def run():
    if os.geteuid() != 0:
        raise RuntimeError('disposable ownership fixture requires root')
    service = pwd.getpwnam('nobody')
    with tempfile.TemporaryDirectory(prefix='t4panel-state-permissions-') as name:
        root = Path(name)
        root.chmod(0o755)
        source, archives, restored, target = (root / part for part in ('source', 'archives', 'restored', 'target'))
        source.mkdir(mode=0o750)
        os.chown(source, service.pw_uid, service.pw_gid)
        for directory in (archives, restored):
            directory.mkdir(mode=0o700)
        target.mkdir(mode=0o755)
        tree = source / TOKEN
        tree.mkdir(mode=0o750)
        os.chown(tree, service.pw_uid, service.pw_gid)
        data = tree / 'td.binlog'
        data.write_bytes(b'synthetic state')
        data.chmod(0o600)
        os.chown(data, service.pw_uid, service.pw_gid)
        result = capture(BOT, TOKEN, OPERATION, KEY, source, archives,
                         service_uid=service.pw_uid, service_gid=service.pw_gid)
        archive = archives / f'telegram-state-{BOT}-{OPERATION}.tar.gz'
        staged = restored / f'telegram-state-{BOT}-{OPERATION}'
        result = restore_staged(BOT, TOKEN, OPERATION, KEY, result['tag'], archive, staged,
                                service_uid=service.pw_uid, service_gid=service.pw_gid)
        assert result['servicePrepared']
        assert cat_as('nobody', staged / 'tree' / 'td.binlog').returncode != 0
        fake_target = target / 'state'
        os.rename(staged / 'tree', fake_target)
        service_read = cat_as('nobody', fake_target / 'td.binlog')
        assert service_read.returncode == 0 and service_read.stdout == b'synthetic state'
        assert cat_as('www-data', fake_target / 'td.binlog').returncode != 0
    print('staged Telegram state isolates service ownership and remains private until moved')


if __name__ == '__main__':
    run()
