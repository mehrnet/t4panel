#!/usr/bin/env python3
"""Validate and unpack an offline backup into a new isolated directory."""
import hashlib
import ctypes
import errno
import json
import os
from pathlib import Path
import shutil
import stat
import tarfile
import tempfile

import t4panel_backup_manifest as spec
import t4panel_backup_auth as auth


def publish_new(staging, destination):
    """Publish atomically without replacing a concurrently created destination."""
    libc = ctypes.CDLL(None, use_errno=True)
    rename = libc.renameat2
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(staging), -100, os.fsencode(destination), 1) != 0:
        code = ctypes.get_errno()
        if code == errno.EEXIST:
            raise FileExistsError(code, os.strerror(code), str(destination))
        raise OSError(code, os.strerror(code), str(destination))


def manifest_from(archive):
    first = archive.next()
    if first is None or first.name != "manifest.json" or not first.isfile() or first.size > spec.MAX_MANIFEST:
        raise ValueError("backup manifest is missing or oversized")
    source = archive.extractfile(first)
    if source is None:
        raise ValueError("cannot read backup manifest")
    return spec.validate(json.loads(source.read(spec.MAX_MANIFEST + 1)))


def copy_checked(source, target, expected_hash, size, check_space=None):
    hasher = hashlib.sha256()
    count = 0
    with target.open("xb") as output:
        os.fchmod(output.fileno(), 0o600)
        while chunk := source.read(1024 * 1024):
            if check_space is not None:
                check_space()
            count += len(chunk)
            if count > size:
                raise ValueError("backup file exceeds declared size")
            hasher.update(chunk)
            output.write(chunk)
        if count != size or hasher.hexdigest() != expected_hash:
            raise ValueError("backup file integrity mismatch")
        output.flush()
        os.fsync(output.fileno())


def unpack_entries(archive, staging, manifest, check_space=None):
    sql = archive.next()
    if (sql is None or sql.name != "database.sql" or not sql.isfile()
            or sql.size > spec.MAX_FILE):
        raise ValueError("backup SQL is missing or oversized")
    source = archive.extractfile(sql)
    if source is None:
        raise ValueError("cannot read SQL snapshot")
    copy_checked(source, staging / "database.sql", manifest["sqlSha256"], sql.size, check_space)
    tree = staging / "tree"
    tree.mkdir(mode=0o700)
    links = []
    directories = []
    for item in manifest["files"]:
        member = archive.next()
        if member is None or member.name.rstrip("/") != "tree/" + item["path"]:
            raise ValueError("backup entry does not match manifest")
        target = tree / item["path"]
        if item["type"] == "dir" and member.isdir():
            target.mkdir(mode=0o700)
            directories.append((target, item))
        elif item["type"] == "file" and member.isfile() and member.size == item["size"]:
            source = archive.extractfile(member)
            if source is None:
                raise ValueError("cannot read backup file")
            copy_checked(source, target, item["sha256"], item["size"], check_space)
            sync_metadata(target, item)
        elif item["type"] == "link" and member.issym() and member.linkname == item["target"]:
            links.append((target, item))
        else:
            raise ValueError("backup member type does not match manifest")
    if archive.next() is not None:
        raise ValueError("backup contains unexpected members")
    for target, item in links:
        target.symlink_to(item["target"])
    root = tree.resolve()
    for target, _ in links:
        resolved = target.resolve(strict=False)
        if resolved != root and root not in resolved.parents:
            raise ValueError("backup symlink resolves outside the worktree")
    for target, item in links:
        restore_time(target, item, follow_symlinks=False)
    for target, item in reversed(directories):
        sync_metadata(target, item, directory=True)
    sync_directory(tree)


def sync_metadata(target, item, *, directory=False):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    if directory:
        flags |= os.O_DIRECTORY
    descriptor = os.open(target, flags)
    try:
        os.fchmod(descriptor, item["mode"])
        if "mtimeNs" in item:
            os.utime(descriptor, ns=(item["mtimeNs"], item["mtimeNs"]))
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def remove_staging(staging):
    # Restored directories may already have read-only modes when a later
    # verification or sync fails. Make only real directories in the private
    # staging tree removable; never follow links while cleaning up.
    for current, dirs, _files in os.walk(staging, topdown=True, followlinks=False):
        for name in dirs:
            path = Path(current) / name
            if stat.S_ISDIR(path.lstat().st_mode):
                path.chmod(0o700)
    shutil.rmtree(staging)


def restore_time(target, item, *, follow_symlinks=True):
    if "mtimeNs" in item:
        os.utime(target, ns=(item["mtimeNs"], item["mtimeNs"]), follow_symlinks=follow_symlinks)


def restore(archive_path, destination, expected_bot, *, key=None, tag=None, check_space=None):
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("restore destination already exists")
    staging = Path(tempfile.mkdtemp(prefix=".t4panel-restore-", dir=destination.parent))
    try:
        descriptor = os.open(archive_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > auth.MAX_ARCHIVE:
                raise ValueError("backup must be a bounded regular file")
            if key is not None or tag is not None:
                with tempfile.TemporaryFile(dir=staging) as verified:
                    auth.copy_authenticated(source, verified, expected_bot, key, tag, check_space)
                    manifest = unpack_verified(verified, staging, expected_bot, check_space)
            else:
                manifest = unpack_verified(source, staging, expected_bot, check_space)
        if check_space is not None:
            check_space()
        sync_directory(staging)
        publish_new(staging, destination)
        staging = None
        try:
            sync_directory(destination.parent)
        except OSError as error:
            raise OSError("restore was published but its durability is unknown; inspect the destination") from error
        return manifest
    finally:
        if staging is not None:
            remove_staging(staging)


def unpack_verified(source, staging, expected_bot, check_space=None):
    with tarfile.open(fileobj=source, mode="r:gz") as archive:
        manifest = manifest_from(archive)
        if manifest["botId"] != expected_bot:
            raise ValueError("backup belongs to another bot")
        unpack_entries(archive, staging, manifest, check_space)
        return manifest
