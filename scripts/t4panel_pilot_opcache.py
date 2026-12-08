#!/usr/bin/env python3
"""Invalidate only the static test bot's PHP config in its local FPM pool."""
import json
import os
from pathlib import Path
import secrets
import stat
import sys

from t4panel_pilot_fastcgi import call
from t4panel_pilot_fpm_identity import BOT, FpmIdentity, RUNTIME

TARGET = Path('/t4panel/8863203143/config.php')


def stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def source(target, nonce):
    literal = "'" + str(target).replace('\\', '\\\\').replace("'", "\\'") + "'"
    return ("<?php header('Content-Type: application/json'); "
            "$s = function_exists('opcache_get_status') ? opcache_get_status(false) : false; "
            "$enabled = is_array($s) && !empty($s['opcache_enabled']); "
            f"$done = $enabled ? opcache_invalidate({literal}, true) : false; "
            f"echo json_encode(['nonce'=>'{nonce}', 'enabled'=>$enabled, 'invalidated'=>$done]);").encode()


def inspect(runtime, target, uid):
    if (not runtime.is_absolute() or os.path.realpath(runtime) != str(runtime)
            or not target.is_absolute() or os.path.realpath(target) != str(target)):
        raise ValueError('unsafe test-bot FPM paths')
    target_info, info, socket_info = target.lstat(), runtime.lstat(), (runtime / 'web.sock').lstat()
    if (not stat.S_ISREG(target_info.st_mode) or target_info.st_nlink != 1
            or not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, uid) or info.st_mode & 0o002
            or not stat.S_ISSOCK(socket_info.st_mode)):
        raise ValueError('unsafe test-bot FPM files')
    return target_info, info, socket_info


def validate_result(content, nonce):
    result = json.loads(content)
    if (not isinstance(result, dict) or set(result) != {'nonce', 'enabled', 'invalidated'}
            or result['nonce'] != nonce or type(result['enabled']) is not bool
            or type(result['invalidated']) is not bool or (result['enabled'] and not result['invalidated'])
            or (not result['enabled'] and result['invalidated'])):
        raise RuntimeError('FPM cache invalidation was not confirmed')
    return {'botId': BOT, 'opcacheEnabled': result['enabled'], 'invalidated': result['invalidated'],
            'serviceRestarted': False}


def unchanged(runtime, target, expected, uid):
    target_info, info, socket_info = inspect(runtime, target, uid)
    if (stamp(target_info) != stamp(expected[0]) or (info.st_dev, info.st_ino) != (expected[1].st_dev, expected[1].st_ino)
            or (socket_info.st_dev, socket_info.st_ino) != (expected[2].st_dev, expected[2].st_ino)):
        raise RuntimeError('test-bot FPM files changed')


def cleanup(directory, name, created):
    if created is None:
        return
    try:
        current = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if (current.st_dev, current.st_ino) == (created.st_dev, created.st_ino):
            os.unlink(name, dir_fd=directory)
    except FileNotFoundError:
        pass


def invalidate(runtime, target, uid, gid, verify):
    runtime, target = Path(runtime), Path(target)
    expected = inspect(runtime, target, uid)
    directory = os.open(runtime, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    descriptor = None
    name = '.t4panel-opcache-' + secrets.token_hex(16) + '.php'
    nonce = secrets.token_hex(16)
    created = None
    try:
        verify()
        if (os.fstat(directory).st_dev, os.fstat(directory).st_ino) != (expected[1].st_dev, expected[1].st_ino):
            raise RuntimeError('test-bot runtime changed')
        descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                             0o600, dir_fd=directory)
        created = os.fstat(descriptor)
        os.fchown(descriptor, 0, gid)
        os.fchmod(descriptor, 0o640)
        with os.fdopen(descriptor, 'wb', closefd=False) as output:
            output.write(source(target, nonce))
            output.flush()
            os.fsync(descriptor)
        created = os.fstat(descriptor)
        verify()
        content = call(runtime / 'web.sock', runtime / name)
        current = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if stamp(current) != stamp(created):
            raise RuntimeError('temporary FPM probe changed')
        verify()
        unchanged(runtime, target, expected, uid)
        return validate_result(content, nonce)
    finally:
        try:
            if descriptor is not None:
                os.close(descriptor)
            cleanup(directory, name, created)
        finally:
            os.close(directory)


def main():
    if len(sys.argv) != 1:
        return 2
    try:
        identity = FpmIdentity()
        print(json.dumps(invalidate(RUNTIME, TARGET, identity.uid, identity.gid, identity.verify), separators=(',', ':')))
        return 0
    except Exception:
        print('test-bot FPM cache inspection or invalidation failed', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
