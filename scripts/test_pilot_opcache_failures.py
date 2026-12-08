#!/usr/bin/env python3
"""Exercise failures and cleanup of the test-pilot cache helper."""
import pwd
from unittest import mock

import t4panel_pilot_opcache as OPCACHE


def failure_responses(endpoint, target, account):
    for response in (b'{}', b'not-json'):
        with mock.patch.object(OPCACHE, 'call', return_value=response):
            try:
                OPCACHE.invalidate(endpoint, target, account.pw_uid, account.pw_gid, lambda: None)
                raise AssertionError('unconfirmed invalidation accepted')
            except (ValueError, RuntimeError):
                pass
        assert not list(endpoint.glob('.t4panel-opcache-*.php'))
    with mock.patch.object(OPCACHE.os, 'fchown', side_effect=PermissionError('injected')):
        try:
            OPCACHE.invalidate(endpoint, target, account.pw_uid, account.pw_gid, lambda: None)
            raise AssertionError('failed setup accepted')
        except PermissionError:
            pass
    assert not list(endpoint.glob('.t4panel-opcache-*.php'))


def failure_identity(endpoint, tree, account):
    target = tree / 'config.php'
    calls = []
    def failed_identity():
        calls.append(True)
        if len(calls) == 2:
            raise RuntimeError('injected identity change')
    try:
        OPCACHE.invalidate(endpoint, target, account.pw_uid, account.pw_gid, failed_identity)
        raise AssertionError('changed FPM identity accepted')
    except RuntimeError:
        pass
    assert not list(endpoint.glob('.t4panel-opcache-*.php'))
    link = tree / 'linked-config.php'
    link.symlink_to(target)
    try:
        try:
            OPCACHE.invalidate(endpoint, link, account.pw_uid, account.pw_gid, lambda: None)
            raise AssertionError('config symlink accepted')
        except ValueError:
            pass
    finally:
        link.unlink()


def failure_edit(endpoint, target, account):
    original = target.read_bytes()
    def change_target(_socket, _filename):
        target.write_bytes(original + b'\n')
        return b'{}'
    try:
        with mock.patch.object(OPCACHE, 'call', side_effect=change_target):
            try:
                OPCACHE.invalidate(endpoint, target, account.pw_uid, account.pw_gid, lambda: None)
                raise AssertionError('concurrent config edit accepted')
            except RuntimeError:
                pass
    finally:
        target.write_bytes(original)
    assert not list(endpoint.glob('.t4panel-opcache-*.php'))


def exercise(endpoint, tree):
    account, target = pwd.getpwnam('www-data'), tree / 'config.php'
    failure_responses(endpoint, target, account)
    failure_identity(endpoint, tree, account)
    failure_edit(endpoint, target, account)
