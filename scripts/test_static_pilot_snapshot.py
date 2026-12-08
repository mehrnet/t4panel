#!/usr/bin/env python3
"""Exercise the fixed static-pilot config snapshot on disposable services."""
import base64
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from unittest import mock

import t4panel_pilot_snapshot_store as store
from t4panel_pilot_php_preview import CHECK

BOT = '8863203143'


def reject(function):
    try:
        function()
    except (ValueError, OSError):
        return
    raise AssertionError('unsafe snapshot was accepted')


def tampering(parent, token, vault):
    record_name, receipt_name = store.names(token)
    record, receipt = vault / record_name, vault / receipt_name
    original, seal = record.read_bytes(), receipt.read_bytes()
    try:
        receipt.chmod(0o644)
        reject(lambda: store.load(parent, token))
        receipt.chmod(0o600)
        record.write_bytes(original + b' ')
        reject(lambda: store.load(parent, token))
        record.write_bytes(original)
        receipt.write_bytes(b'{"schema":1,"schema":1}')
        reject(lambda: store.load(parent, token))
        receipt.write_bytes(seal)
        real = vault / 'synthetic-link-target'
        record.rename(real)
        record.symlink_to(real.name)
        try:
            reject(lambda: store.load(parent, token))
        finally:
            record.unlink()
            real.rename(record)
    finally:
        record.write_bytes(original)
        receipt.write_bytes(seal)
        receipt.chmod(0o600)


def interrupted(parent, vault, value):
    token = '1' * 32
    record, receipt = store.names(token)
    count = []

    def confirm():
        count.append(True)
        if len(count) == 2:
            raise ValueError('synthetic changed config')

    with mock.patch.object(store.secrets, 'token_hex', return_value=token):
        reject(lambda: store.create(parent, value, CHECK.PREP.ACCOUNT.write_new, confirm))
    assert (vault / record).is_file() and not (vault / receipt).exists()
    reject(lambda: store.load(parent, token))
    (vault / record).unlink()


def invalid_records(value):
    invalid = (
        {**value, 'botId': '8973044179'},
        {**value, 'mode': 0o10000},
        {**value, 'uid': True},
        {**value, 'content': value['content'] + '!'},
        {**value, 'sha256': '0' * 64},
        {**value, 'attributes': value['attributes'] + value['attributes']},
    )
    for changed in invalid:
        reject(lambda: store.validate(changed))


def exercise(digest, tree, vault):
    config = tree / 'config.php'
    original = config.read_bytes()
    os.setxattr(config, 'user.t4panel_snapshot', b'synthetic attribute')
    subprocess.run(['setfacl', '-m', 'u:t4pilot886320:r--', str(config)], check=True)
    info, acl = config.stat(), os.getxattr(config, 'system.posix_acl_access')
    helper = Path(__file__).with_name('snapshot-static-pilot-config.py')
    try:
        result = subprocess.run([sys.executable, str(helper), digest], capture_output=True, text=True, timeout=40)
        assert result.returncode == 0 and not result.stderr
        data = json.loads(result.stdout)
        assert set(data) == {'botId', 'snapshotId', 'pointInTimeOnly', 'runtimeChanged'}
        assert data['botId'] == BOT and data['pointInTimeOnly'] and not data['runtimeChanged']
        verifier = Path(__file__).with_name('verify-static-pilot-config-snapshot.py')
        checked = subprocess.run([sys.executable, str(verifier), data['snapshotId']],
                                 capture_output=True, text=True, timeout=15)
        assert checked.returncode == 0 and not checked.stderr
        assert json.loads(checked.stdout) == {'botId': BOT, 'snapshotId': data['snapshotId'],
                                              'verified': True, 'restoreTested': False}
        denied = subprocess.run([sys.executable, str(verifier), '../other'], capture_output=True, text=True, timeout=15)
        assert denied.returncode != 0 and not denied.stdout
        parent = CHECK.PREP.ACCOUNT.vault_fd(vault)
        try:
            value = store.load(parent, data['snapshotId'])
            assert base64.b64decode(value['content']) == original
            assert (value['uid'], value['gid'], value['mode']) == (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode))
            assert {'name': base64.b64encode(b'user.t4panel_snapshot').decode(),
                    'value': base64.b64encode(b'synthetic attribute').decode()} in value['attributes']
            assert {'name': base64.b64encode(b'system.posix_acl_access').decode(),
                    'value': base64.b64encode(acl).decode()} in value['attributes']
            invalid_records(value)
            tampering(parent, data['snapshotId'], vault)
            interrupted(parent, vault, value)
            assert store.load(parent, data['snapshotId']) == value
            for name in store.names(data['snapshotId']):
                assert stat.S_IMODE((vault / name).stat().st_mode) == 0o600
        finally:
            os.close(parent)
        assert config.read_bytes() == original
        denied = subprocess.run([sys.executable, str(helper), '0' * 64], capture_output=True, text=True, timeout=40)
        assert denied.returncode != 0 and not denied.stdout
        return data['snapshotId']
    finally:
        os.removexattr(config, 'user.t4panel_snapshot')
        subprocess.run(['setfacl', '-b', str(config)], check=True)
