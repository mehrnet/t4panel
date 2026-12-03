#!/usr/bin/env python3
"""Offline local Bot API state snapshots; the caller must prove the bot is closed."""
import hashlib
import hmac
import os
from pathlib import Path
import stat
import tarfile
import tempfile

import t4panel_backup_auth as auth
import t4panel_backup_build as build
import t4panel_backup_paths as paths
import t4panel_backup_restore as restore
from t4panel_local_webhook import TOKEN

TEST_BOTS = frozenset(('8863203143', '8973044179'))
MAX_FILES = 10000
MAX_BYTES = 512 * 1024 * 1024
MAX_ARCHIVE = MAX_BYTES + 128 * 1024 * 1024
EMPTY_SQL = hashlib.sha256(b'').hexdigest()


class BoundedArchive:
    def __init__(self, source):
        self.source = source
        self.total = 0

    def read(self, length):
        chunk = self.source.read(min(length, MAX_ARCHIVE + 1 - self.total))
        self.total += len(chunk)
        if self.total > MAX_ARCHIVE:
            raise ValueError('Telegram state archive exceeds limit')
        return chunk


def _key(bot, token, operation, key):
    match = TOKEN.fullmatch(token) if isinstance(token, str) else None
    if (not isinstance(bot, str) or bot not in TEST_BOTS or not isinstance(operation, str) or len(operation) != 32
            or any(char not in '0123456789abcdef' for char in operation)
            or not isinstance(key, bytes) or not 32 <= len(key) <= 64
            or match is None or match.group(1) != bot):
        raise ValueError('invalid Telegram state snapshot identity')
    message = b't4panel-telegram-state-v1\0' + bot.encode() + b'\0' + operation.encode() + b'\0' + token.encode()
    return hmac.new(key, message, hashlib.sha256).digest()


def _private_directory(root, owner):
    root = Path(root)
    info = root.lstat()
    if (not root.is_absolute() or os.path.realpath(root) != str(root) or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != owner or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError('unsafe private snapshot directory')
    return root


def _check_entries(tree, token, uid, gid):
    secret = token.split(':', 1)[1]
    root = paths.open_root(tree)
    try:
        info = os.fstat(root)
        if (info.st_uid, info.st_gid) != (uid, gid) or info.st_mode & 0o022:
            raise ValueError('unexpected Telegram state owner')
        device, count, size = info.st_dev, 0, 0
        for current, dirs, files, parent in os.fwalk('.', dir_fd=root, follow_symlinks=False,
                                                     onerror=build.reject_walk_error):
            for name in dirs + files:
                info = os.stat(name, dir_fd=parent, follow_symlinks=False)
                count += 1
                if stat.S_ISREG(info.st_mode):
                    size += info.st_size
                if ((info.st_uid, info.st_gid) != (uid, gid) or info.st_dev != device
                        or info.st_mode & 0o022
                        or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
                        or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1)
                        or token in os.path.join(current, name) or secret in os.path.join(current, name)
                        or count > MAX_FILES or size > MAX_BYTES):
                    raise ValueError('unsupported Telegram state tree')
    finally:
        os.close(root)
    return build.tree_entries(tree)


def capture(bot, token, operation, key, source_root, destination_root, *, service_uid, service_gid, owner=0):
    """Capture a closed, immutable test-bot directory without including its token in paths."""
    derived = _key(bot, token, operation, key)
    match = TOKEN.fullmatch(token) if isinstance(token, str) else None
    if (match is None or match.group(1) != bot or type(service_uid) is not int or service_uid < 0
            or type(service_gid) is not int or service_gid < 0):
        raise ValueError('invalid Telegram state snapshot configuration')
    if token in str(destination_root) or token.split(':', 1)[1] in str(destination_root):
        raise ValueError('invalid private snapshot directory')
    destination_root = _private_directory(destination_root, owner)
    source_root = Path(source_root)
    destination = destination_root / f'telegram-state-{bot}-{operation}.tar.gz'
    try:
        if not source_root.is_absolute() or os.path.realpath(source_root) != str(source_root):
            raise ValueError('unsafe source root')
        source_info = source_root.lstat()
        if (not stat.S_ISDIR(source_info.st_mode) or (source_info.st_uid, source_info.st_gid) != (service_uid, service_gid)
                or source_info.st_mode & 0o022):
            raise ValueError('unsafe source root')
        tree = source_root / token
        entries = _check_entries(tree, token, service_uid, service_gid)
        with tempfile.TemporaryDirectory(prefix='.telegram-snapshot-', dir=destination_root) as temporary:
            sql = Path(temporary) / 'empty.sql'
            staged = Path(temporary) / 'state.tar.gz'
            sql.write_bytes(b'')
            sql.chmod(0o600)
            manifest = build.build(bot, tree, sql, staged)
            if _check_entries(tree, token, service_uid, service_gid) != entries or manifest['files'] != entries:
                raise ValueError('Telegram state changed while snapshotting')
            if staged.stat().st_size > MAX_ARCHIVE:
                raise ValueError('Telegram state archive exceeds limit')
            with staged.open('rb') as archive:
                tag = auth.signature(BoundedArchive(archive), bot, derived)
            os.link(staged, destination, follow_symlinks=False)
            restore.sync_directory(destination_root)
        return {'botId': bot, 'operationId': operation, 'tag': tag, 'files': len(entries),
                'bytes': sum(item.get('size', 0) for item in entries)}
    except Exception:
        raise ValueError('Telegram state snapshot failed; inspect the protected source and destination') from None


def _prepare_service_tree(staging, manifest, uid, gid):
    root = paths.open_root(staging / 'tree')
    try:
        for item in manifest['files']:
            parent, name = paths.open_parent(root, item['path'])
            try:
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
                if item['type'] == 'dir':
                    flags |= os.O_DIRECTORY
                descriptor = os.open(name, flags, dir_fd=parent)
                try:
                    info = os.fstat(descriptor)
                    if ((item['type'] == 'dir' and not stat.S_ISDIR(info.st_mode))
                            or (item['type'] == 'file' and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))):
                        raise ValueError('Telegram state staging changed')
                    os.fchown(descriptor, uid, gid)
                    os.fchmod(descriptor, item['mode'])
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            finally:
                os.close(parent)
        os.fchown(root, uid, gid)
        os.fchmod(root, 0o700)
        os.fsync(root)
    finally:
        os.close(root)


def restore_staged(bot, token, operation, key, tag, archive, destination, *, owner=0,
                   service_uid=None, service_gid=None):
    """Authenticate and restore to a new private staging directory; never install it."""
    derived = _key(bot, token, operation, key)
    if ((service_uid is None) != (service_gid is None)
            or (service_uid is not None and (type(service_uid) is not int or not 1 <= service_uid <= 4294967294
                                              or type(service_gid) is not int or not 1 <= service_gid <= 4294967294))):
        raise ValueError('invalid target Telegram service identity')
    archive, destination = Path(archive), Path(destination)
    secret = token.split(':', 1)[1]
    if any(secret in str(path) for path in (archive, destination)):
        raise ValueError('invalid private Telegram state path')
    if (archive.name != f'telegram-state-{bot}-{operation}.tar.gz'
            or destination.name != f'telegram-state-{bot}-{operation}'):
        raise ValueError('invalid Telegram state staging name')
    _private_directory(archive.parent, owner)
    parent = _private_directory(destination.parent, owner)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError('Telegram state staging destination exists')
    staging = Path(tempfile.mkdtemp(prefix='.telegram-restore-', dir=parent))
    try:
        descriptor = os.open(archive, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        with os.fdopen(descriptor, 'rb') as source, tempfile.TemporaryFile(dir=staging) as verified:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > MAX_ARCHIVE):
                raise ValueError('unsafe Telegram state archive')
            auth.copy_authenticated(BoundedArchive(source), verified, bot, derived, tag)
            with tarfile.open(fileobj=verified, mode='r:gz') as tar:
                manifest = restore.manifest_from(tar)
                sql = tar.next()
                if sql is None or sql.name != 'database.sql' or not sql.isfile() or sql.size != 0:
                    raise ValueError('invalid Telegram state archive')
            if (manifest['botId'] != bot or 'database' in manifest or manifest['sqlSha256'] != EMPTY_SQL
                    or len(manifest['files']) > MAX_FILES
                    or sum(item.get('size', 0) for item in manifest['files']) > MAX_BYTES
                    or any(item['type'] == 'link' for item in manifest['files'])):
                raise ValueError('invalid Telegram state manifest')
            verified.seek(0)
            restore.unpack_verified(verified, staging, bot)
        if service_uid is not None:
            _prepare_service_tree(staging, manifest, service_uid, service_gid)
        restore.sync_directory(staging)
        restore.publish_new(staging, destination)
        staging = None
        try:
            restore.sync_directory(parent)
        except OSError:
            raise OSError('Telegram state was staged but its durability is unknown; inspect it before retrying') from None
        return {'botId': bot, 'operationId': operation, 'staged': True,
                'servicePrepared': service_uid is not None}
    finally:
        if staging is not None:
            restore.remove_staging(staging)
