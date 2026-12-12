#!/usr/bin/env python3
"""Pin a marker-aware agent and attest its systemd startup for journal imports."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat

from t4panel_backup_transfer_auth import _file, _signature
from t4panel_database_registry_writer import directory
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_webhook_config import unique_fields
from t4panel_write_transfer_io import MARKER, read_file

HEX = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)
INVOCATION = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)


def private_file(path, limit):
    path = Path(path)
    root = private_root(path.parent, 0)
    parent = os.open(root, DIR)
    try:
        fd, before = _file(parent, path.name, os.fstat(parent).st_dev, limit)
        try:
            data = os.read(fd, limit + 1)
            named = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            if (len(data) != before.st_size or _signature(os.fstat(fd)) != _signature(before)
                    or _signature(named) != _signature(before)
                    or (root.lstat().st_dev, root.lstat().st_ino) != (os.fstat(parent).st_dev, os.fstat(parent).st_ino)):
                raise ValueError('guard file changed while reading')
            return data
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def policy(path, expected):
    raw = private_file(path, 8192)
    value = json.loads(raw, object_pairs_hook=unique_fields)
    if (not isinstance(value, dict) or set(value) != {'schema', 'compatibleSha256'}
            or type(value['schema']) is not int or value['schema'] != 1
            or not isinstance(value['compatibleSha256'], list) or not 1 <= len(value['compatibleSha256']) <= 32
            or any(not isinstance(item, str) or not HEX.fullmatch(item) for item in value['compatibleSha256'])
            or value['compatibleSha256'] != sorted(set(value['compatibleSha256'])) or expected not in value['compatibleSha256']):
        raise ValueError('agent is not approved for bot journal imports')
    return hashlib.sha256(raw).hexdigest()


def executable(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('agent executable path must be absolute')
    for item in (path, *path.parents):
        info = item.lstat()
        if info.st_uid != 0:
            raise ValueError('unsafe agent executable ancestor')
        if not stat.S_ISLNK(info.st_mode) and info.st_mode & 0o022:
            if not (stat.S_ISDIR(info.st_mode) and info.st_mode & stat.S_ISVTX):
                raise ValueError('unsafe agent executable ancestor')
    resolved = path.resolve(strict=True)
    parent = directory(resolved.parent, 0)
    try:
        fd = os.open(resolved.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
        try:
            before = os.fstat(fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_uid != 0 or before.st_nlink != 1
                    or before.st_mode & 0o022 or not before.st_mode & 0o111
                    or not 0 < before.st_size <= 128 * 1024 * 1024):
                raise ValueError('unsafe compatible agent executable')
            digest = hashlib.sha256()
            with os.fdopen(fd, 'rb', closefd=False) as source:
                while chunk := source.read(1024 * 1024):
                    digest.update(chunk)
            current = os.stat(resolved.name, dir_fd=parent, follow_symlinks=False)
            if _signature(before) != _signature(os.fstat(fd)) or _signature(before) != _signature(current):
                raise ValueError('agent executable changed during startup')
            return digest.hexdigest()
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def journal(path, owner):
    root = Path(path)
    info = root.lstat()
    if (not root.is_absolute() or os.path.realpath(root) != str(root) or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != owner or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError('unsafe startup journal')
    fd = os.open(root, DIR)
    try:
        if (os.fstat(fd).st_dev, os.fstat(fd).st_ino) != (info.st_dev, info.st_ino):
            raise ValueError('startup journal changed')
        if read_file(fd, '.initialized', owner, info.st_dev, 128) != MARKER:
            raise ValueError('invalid startup journal marker')
        if os.path.lexists(root / '.import-pending'):
            raise RuntimeError('a global journal import is incomplete')
        return info.st_dev, info.st_ino
    finally:
        os.close(fd)


def document(invocation, digest, policy_digest, journal_identity):
    if not isinstance(invocation, str) or not INVOCATION.fullmatch(invocation):
        raise ValueError('invalid systemd invocation identity')
    return {'schema': 1, 'invocation': invocation, 'agentSha256': digest, 'policySha256': policy_digest,
            'journalDevice': journal_identity[0], 'journalInode': journal_identity[1]}


def attestation_directory(path):
    root = Path(path)
    if not root.is_absolute() or root.name in ('', '.', '..'):
        raise ValueError('unsafe startup attestation directory')
    parent = directory(root.parent, 0)
    try:
        try:
            os.mkdir(root.name, 0o700, dir_fd=parent)
            os.fsync(parent)
        except FileExistsError:
            pass
        named = os.stat(root.name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISDIR(named.st_mode) or named.st_uid != 0 or stat.S_IMODE(named.st_mode) != 0o700:
            raise ValueError('unsafe startup attestation directory')
        opened = os.open(root.name, DIR, dir_fd=parent)
        try:
            current, actual = root.lstat(), os.fstat(opened)
            if (named.st_dev, named.st_ino) != (actual.st_dev, actual.st_ino) or (
                    current.st_dev, current.st_ino) != (actual.st_dev, actual.st_ino):
                raise ValueError('startup attestation directory changed')
        finally:
            os.close(opened)
    finally:
        os.close(parent)
    return private_root(root, 0)


def publish(root, value):
    root = private_root(Path(root), 0)
    parent = os.open(root, DIR)
    stage = '.startup-' + secrets.token_hex(16)
    try:
        try:
            private_file(root / 'current.json', 4096)
        except FileNotFoundError:
            pass
        fd = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                     0o600, dir_fd=parent)
        try:
            data = (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')
            if os.write(fd, data) != len(data):
                raise OSError('incomplete startup attestation')
            os.fsync(fd)
        finally:
            os.close(fd)
        named, opened = root.lstat(), os.fstat(parent)
        if (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino):
            raise ValueError('startup attestation directory changed')
        os.replace(stage, 'current.json', src_dir_fd=parent, dst_dir_fd=parent)
        os.fsync(parent)
    finally:
        try:
            os.unlink(stage, dir_fd=parent)
        except FileNotFoundError:
            pass
        os.close(parent)


def attest(invocation, agent, policy_path, journal_root, owner, attestation_root):
    if os.geteuid() != 0 or type(owner) is not int or owner <= 0:
        raise PermissionError('journal startup guard requires root')
    digest = executable(agent)
    value = document(invocation, digest, policy(policy_path, digest), journal(journal_root, owner))
    attestation_directory(attestation_root)
    publish(attestation_root, value)
    return {'ready': True}


def verify(invocation, digest, policy_path, journal_root, owner, attestation_root):
    if os.geteuid() != 0 or not isinstance(digest, str) or not HEX.fullmatch(digest):
        raise ValueError('invalid journal startup verification')
    expected = document(invocation, digest, policy(policy_path, digest), journal(journal_root, owner))
    raw = private_file(Path(attestation_root) / 'current.json', 4096)
    value = json.loads(raw, object_pairs_hook=unique_fields)
    encoded = (json.dumps(expected, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')
    if value != expected or not hmac.compare_digest(raw, encoded):
        raise RuntimeError('compatible agent startup was not attested')
