#!/usr/bin/env python3
"""Apply a validated identity plan only inside a private recovery stage."""
import base64
import os
from pathlib import Path
import stat

import t4panel_backup_build as build
import t4panel_backup_metadata_capture as captured
import t4panel_backup_paths as paths
import t4panel_recovery_identity_map as identity
from t4panel_telegram_install_paths import private_root
from t4panel_write_transfer_format import OPERATION

APPROVED = frozenset(('8863203143', '8973044179'))
REQUIRED_CAPABILITIES = (1 << 0) | (1 << 1) | (1 << 3)


class MissingRecoveryCapabilities(PermissionError):
    pass


def require_capabilities():
    """Fail before changing ownership if root cannot restore the planned metadata."""
    if os.geteuid() != 0:
        raise PermissionError('identity mapping requires root')
    with open('/proc/self/status', 'rb') as source:
        status = source.read(65537)
    entries = [line.split()[1:] for line in status.splitlines() if line.startswith(b'CapEff:')]
    if len(status) > 65536 or len(entries) != 1 or len(entries[0]) != 1:
        raise PermissionError('effective recovery capabilities cannot be observed')
    try:
        effective = int(entries[0][0], 16)
    except ValueError:
        raise PermissionError('effective recovery capabilities cannot be observed') from None
    if effective & REQUIRED_CAPABILITIES != REQUIRED_CAPABILITIES:
        raise MissingRecoveryCapabilities('identity mapping requires CAP_CHOWN, CAP_DAC_OVERRIDE and CAP_FOWNER')


def stage_tree(stage, bot, operation):
    if not isinstance(bot, str) or bot not in APPROVED:
        raise ValueError('identity mapping is limited to the approved test bots')
    if not isinstance(operation, str) or not OPERATION.fullmatch(operation):
        raise ValueError('invalid recovery operation')
    stage = private_root(Path(stage), 0)
    if stage.name != f'.mapping-recovery-{bot}-{operation}':
        raise ValueError('identity mapping requires its private recovery stage')
    private_root(stage / 'tree', 0)
    return stage / 'tree' / 'tree'


def attribute_names(fd):
    names = os.listxattr(fd)
    for name in names:
        raw = os.fsencode(name)
        if raw not in (identity.ACCESS, identity.DEFAULT) and not raw.startswith(b'user.'):
            raise ValueError('unsupported target attribute requires manual recovery')
    return names


def apply_fd(fd, item):
    for name in attribute_names(fd):
        os.removexattr(fd, name)
    os.fchown(fd, item['uid'], item['gid'])
    os.fchmod(fd, item['mode'])
    for name, value in item['xattrs']:
        os.setxattr(fd, base64.b64decode(name), base64.b64decode(value))
    os.utime(fd, ns=(item['mtimeNs'], item['mtimeNs']))
    os.fsync(fd)


def apply_entry(root, item, kind, mount):
    parent, name = paths.open_parent(root, item['path'], expected_mount=mount)
    try:
        before = os.stat(name, dir_fd=parent, follow_symlinks=False)
        flags = os.O_NOFOLLOW | os.O_CLOEXEC
        if kind == 'link':
            fd = os.open(name, os.O_PATH | flags, dir_fd=parent)
        else:
            fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | flags | (os.O_DIRECTORY if kind == 'dir' else 0),
                         dir_fd=parent)
        try:
            opened = os.fstat(fd)
            paths.require_mount(fd, mount)
            if ((opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino)
                    or (kind == 'file' and (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1))
                    or (kind == 'dir' and not stat.S_ISDIR(opened.st_mode))
                    or (kind == 'link' and not stat.S_ISLNK(opened.st_mode))):
                raise ValueError('recovery entry changed during identity mapping')
            if kind == 'link':
                os.chown(name, item['uid'], item['gid'], dir_fd=parent, follow_symlinks=False)
                os.utime(name, ns=(item['mtimeNs'], item['mtimeNs']), dir_fd=parent, follow_symlinks=False)
                os.fsync(parent)
            else:
                apply_fd(fd, item)
            current = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
                raise ValueError('recovery entry was replaced during identity mapping')
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def verify_tree(root, manifest, expected):
    entries = build.tree_entries(root)
    if entries != manifest['files'] or captured.capture(root, entries) != expected:
        raise ValueError('mapped recovery tree differs from the authenticated plan')


def apply(stage, bot, operation, manifest, document):
    require_capabilities()
    root = stage_tree(stage, bot, operation)
    expected = identity.plan(manifest, document)
    if build.tree_entries(root) != manifest['files']:
        raise ValueError('recovery tree differs from the authenticated backup')
    descriptor = paths.open_root(root)
    try:
        mount = paths.mount_id(descriptor)
        pairs = list(zip(expected['entries'], manifest['files']))
        for item, file in pairs:
            if file['type'] != 'dir':
                apply_entry(descriptor, item, file['type'], mount)
        for item, file in reversed(pairs):
            if file['type'] == 'dir':
                apply_entry(descriptor, item, 'dir', mount)
        apply_fd(descriptor, expected['root'])
    finally:
        os.close(descriptor)
    verify_tree(root, manifest, expected)
    return {'botId': bot, 'operationId': operation, 'metadataApplied': True, 'safeToActivate': False}
