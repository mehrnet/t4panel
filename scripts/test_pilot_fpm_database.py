#!/usr/bin/env python3
"""Exercise the test-pilot FPM database probe against disposable MariaDB."""
import os
import pwd
from unittest import mock

import t4panel_pilot_fpm_database as probe


def exercise(endpoint, tree, fpm, record):
    account = pwd.getpwnam('www-data')
    original_config = (tree / 'config.php').read_bytes()
    original_call = probe.call
    observed = []

    def verify():
        if fpm.poll() is not None:
            raise RuntimeError('FPM stopped')
        assert (tree / 'config.php').read_bytes() == original_config

    def inspect_request(socket, script, body):
        info = script.stat()
        assert (info.st_uid, info.st_gid, info.st_mode & 0o777) == (0, account.pw_gid, 0o640)
        assert record['password'].encode() not in script.read_bytes()
        assert record['password'].encode() in body
        observed.append(True)
        return original_call(socket, script, body)

    with mock.patch.object(probe, 'call', side_effect=inspect_request):
        result = probe.probe(endpoint, tree / 'config.php', account.pw_uid, account.pw_gid, record, verify)
    assert result == {'botId': probe.BOT, 'connected': True, 'runtimeChanged': False}
    assert observed == [True]
    assert not list(endpoint.glob('.t4panel-db-probe-*.php'))
    bad = {**record, 'password': ('0' if record['password'][0] != '0' else '1') + record['password'][1:]}
    try:
        probe.probe(endpoint, tree / 'config.php', account.pw_uid, account.pw_gid, bad, verify)
        raise AssertionError('invalid credentials were accepted')
    except RuntimeError as error:
        assert str(error) == 'FPM database connection was not confirmed'
    assert not list(endpoint.glob('.t4panel-db-probe-*.php'))
    calls = []

    def interrupted():
        verify()
        calls.append(True)
        if len(calls) == 2:
            raise RuntimeError('synthetic identity change')

    try:
        probe.probe(endpoint, tree / 'config.php', account.pw_uid, account.pw_gid, record, interrupted)
        raise AssertionError('changed identity was accepted')
    except RuntimeError as error:
        assert str(error) == 'synthetic identity change'
    assert not list(endpoint.glob('.t4panel-db-probe-*.php'))
    before = len(os.listdir('/proc/self/fd'))
    try:
        probe.probe(endpoint, tree / 'config.php', account.pw_uid, account.pw_gid,
                    {**record, 'password': 'x' * 8193}, verify)
        raise AssertionError('oversized credential was accepted')
    except ValueError:
        pass
    assert len(os.listdir('/proc/self/fd')) == before
    verify()
