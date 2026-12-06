#!/usr/bin/env python3
"""Validate an offline, root-protected copy of a legacy Botsaz webhook inbox."""
import hashlib
import json
import os
import re
import stat

from t4panel_telegram_install_paths import DIR, private_root
from t4panel_update_receipts import canonical
from t4panel_update_store import MAX_PAYLOAD
from t4panel_webhook_config import unique_fields

MAX_PENDING = 10_000
MAX_DONE = 100_000
MAX_BYTES = 128 * 1024 * 1024
MAX_MARKER = 4096
ID = re.compile(r'(?:0|[1-9][0-9]{0,18})\Z', re.ASCII)
FALLBACK = re.compile(r'sha256-[a-f0-9]{32}\Z', re.ASCII)
LEGACY_NUMERIC = re.compile(r'[0-9]{1,20}\Z', re.ASCII)


def fallback_done(name):
    return (FALLBACK.fullmatch(name) is not None or
            (LEGACY_NUMERIC.fullmatch(name) is not None
             and (ID.fullmatch(name) is None or int(name) > 9223372036854775807)))


def _update_id(name, suffix):
    if not name.endswith(suffix):
        raise ValueError('unsupported legacy inbox entry')
    value = name[:-len(suffix)] if suffix else name
    if not ID.fullmatch(value) or int(value) > 9223372036854775807:
        raise ValueError('unsupported legacy update ID')
    return int(value)


def _directory(root, name, owner, device):
    fd = os.open(name, DIR, dir_fd=root)
    try:
        info = os.fstat(fd)
        if (info.st_uid != owner or info.st_dev != device or stat.S_IMODE(info.st_mode) != 0o700):
            raise ValueError('unsafe legacy inbox directory')
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read(directory, name, owner, device, limit):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_dev != device
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > limit):
            raise ValueError('unsafe or oversized legacy inbox entry')
        with os.fdopen(fd, 'rb', closefd=False) as source:
            content = source.read(limit + 1)
        after = os.fstat(fd)
        before = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        current = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        if len(content) != info.st_size or before != current:
            raise ValueError('legacy inbox entry changed while reading')
        return content
    finally:
        os.close(fd)


def _pending(content, expected):
    def reject_constant(_value):
        raise ValueError('invalid legacy update JSON')
    payload = json.loads(content.decode('utf-8'), object_pairs_hook=unique_fields, parse_constant=reject_constant)
    if not isinstance(payload, dict) or type(payload.get('update_id')) is not int or payload['update_id'] != expected:
        raise ValueError('legacy update ID does not match its filename')
    if len(canonical(payload).encode('utf-8')) > MAX_PAYLOAD:
        raise ValueError('legacy update exceeds the target inbox limit')
    return payload


def _entries(directory, category, owner, device):
    names = sorted(os.listdir(directory))
    if len(names) > (MAX_PENDING if category == 'pending' else MAX_DONE):
        raise ValueError('legacy inbox has too many entries')
    result, fallback, total = [], [], 0
    for name in names:
        opaque = category == 'done' and fallback_done(name)
        update_id = name if opaque else _update_id(name, '.json' if category == 'pending' else '')
        content = _read(directory, name, owner, device, MAX_PAYLOAD if category == 'pending' else MAX_MARKER)
        if category == 'pending':
            _pending(content, update_id)
        total += len(content)
        if total > MAX_BYTES:
            raise ValueError('legacy inbox exceeds its snapshot limit')
        (fallback if opaque else result).append((update_id, len(content), hashlib.sha256(content).hexdigest()))
    if sorted(os.listdir(directory)) != names:
        raise ValueError('legacy inbox changed while scanning')
    return result, fallback, total


def scan(root, owner=0):
    """Return bounded content hashes; the caller must prove source completeness."""
    if os.geteuid() != 0 or owner != 0:
        raise PermissionError('legacy inbox scanning requires root')
    root = private_root(root, owner)
    fd = os.open(root, DIR)
    try:
        info = os.fstat(fd)
        if sorted(os.listdir(fd)) != ['done', 'pending']:
            raise ValueError('legacy snapshot must contain only pending and done directories')
        directories = []
        try:
            for name in ('pending', 'done'):
                directories.append(_directory(fd, name, owner, info.st_dev))
            pending, _, pending_bytes = _entries(directories[0], 'pending', owner, info.st_dev)
            done, fallback, done_bytes = _entries(directories[1], 'done', owner, info.st_dev)
            if pending_bytes + done_bytes > MAX_BYTES or sorted(os.listdir(fd)) != ['done', 'pending']:
                raise ValueError('legacy inbox exceeds its snapshot limit or changed')
            digest = hashlib.sha256()
            for kind, entries in (('pending', pending), ('done', done), ('done-fallback', fallback)):
                for update_id, size, content_hash in entries:
                    digest.update(f'{kind}\0{update_id}\0{size}\0{content_hash}\n'.encode('ascii'))
            return {'pending': pending, 'done': done, 'fallbackDone': fallback, 'digest': digest.hexdigest(),
                    'bytes': pending_bytes + done_bytes}
        finally:
            for directory in directories:
                os.close(directory)
    finally:
        os.close(fd)


def read_pending(root, update_id, owner=0):
    """Read one canonical ID from a protected snapshot; scan again before commit."""
    root = private_root(root, owner)
    fd = os.open(root, DIR)
    try:
        info = os.fstat(fd)
        directory = _directory(fd, 'pending', owner, info.st_dev)
        try:
            content = _read(directory, f'{update_id}.json', owner, info.st_dev, MAX_PAYLOAD)
            return _pending(content, update_id), len(content), hashlib.sha256(content).hexdigest()
        finally:
            os.close(directory)
    finally:
        os.close(fd)


def read_fallback(root, name, owner=0):
    if not isinstance(name, str) or not fallback_done(name):
        raise ValueError('unsupported legacy fallback marker')
    root = private_root(root, owner)
    fd = os.open(root, DIR)
    try:
        info = os.fstat(fd)
        directory = _directory(fd, 'done', owner, info.st_dev)
        try:
            return _read(directory, name, owner, info.st_dev, MAX_MARKER)
        finally:
            os.close(directory)
    finally:
        os.close(fd)
