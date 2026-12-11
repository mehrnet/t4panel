#!/usr/bin/env python3
"""Build an offline recovery archive from an already-fenced bot snapshot."""
import hashlib
import io
import os
from pathlib import Path
import stat
import tarfile
import tempfile

import t4panel_backup_auth as auth
import t4panel_backup_manifest as spec
import t4panel_backup_metadata_capture as metadata
import t4panel_backup_paths as paths


class DigestReader:
    def __init__(self, source):
        self.source = source
        self.hasher = hashlib.sha256()
        self.size = 0

    def read(self, length):
        data = self.source.read(length)
        self.hasher.update(data)
        self.size += len(data)
        return data


class BoundedWriter:
    def __init__(self, target, limit, check_space=None):
        self.target = target
        self.limit = limit
        self.written = 0
        self.check_space = check_space
        self.checked = -1024 * 1024

    def write(self, data):
        if self.written + len(data) > self.limit:
            raise ValueError("backup archive exceeds size limit")
        if self.check_space is not None and self.written - self.checked >= 1024 * 1024:
            self.check_space()
            self.checked = self.written
        count = self.target.write(data)
        if count != len(data):
            raise OSError("short backup archive write")
        self.written += count
        return count

    def tell(self):
        return self.written

    def flush(self):
        self.target.flush()


def reject_walk_error(error):
    raise ValueError("cannot enumerate the complete snapshot tree") from error


def add_checked_file(archive, path, info, size, expected_hash, *, root_fd=None, expected_mount=None):
    descriptor = (paths.open_file(root_fd, path, expected_mount=expected_mount) if root_fd is not None else
                  os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK))
    with os.fdopen(descriptor, "rb") as source:
        metadata = os.fstat(source.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1 or metadata.st_size != size:
            raise ValueError("snapshot file changed while creating archive")
        reader = DigestReader(source)
        archive.addfile(info, reader)
        if reader.size != size or reader.hasher.hexdigest() != expected_hash:
            raise ValueError("snapshot file changed while creating archive")


def tree_entries(root):
    root_fd = paths.open_root(root)
    entries = []
    total = 0
    try:
        expected_mount = paths.mount_id(root_fd)
        for current, dirs, files, parent in os.fwalk(
                ".", dir_fd=root_fd, follow_symlinks=False, onerror=reject_walk_error):
            paths.require_mount(parent, expected_mount)
            for name in sorted(dirs + files):
                relative = os.path.join(current, name).removeprefix("./")
                info = os.stat(name, dir_fd=parent, follow_symlinks=False)
                mode = stat.S_IMODE(info.st_mode) & 0o777
                record = {"path": spec.safe_path(relative), "mode": mode, "mtimeNs": info.st_mtime_ns}
                if stat.S_ISLNK(info.st_mode):
                    record.update(type="link", target=spec.safe_link(relative, os.readlink(name, dir_fd=parent)))
                elif stat.S_ISDIR(info.st_mode):
                    record.update(type="dir")
                elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    total += info.st_size
                    if total > spec.MAX_TOTAL:
                        raise ValueError("snapshot exceeds uncompressed size limit")
                    record.update(type="file", size=info.st_size,
                                  sha256=digest_entry(root_fd, relative, info, expected_mount=expected_mount))
                else:
                    raise ValueError("unsupported snapshot file type or hard link")
                entries.append(record)
                if len(entries) > spec.MAX_FILES:
                    raise ValueError("snapshot has too many files")
    finally:
        os.close(root_fd)
    return sorted(entries, key=lambda item: item["path"])


def digest_entry(root_fd, relative, expected, *, expected_mount=None):
    if expected.st_size > spec.MAX_FILE:
        raise ValueError("snapshot file exceeds size limit")
    descriptor = (paths.open_file(root_fd, relative) if expected_mount is None else
                  paths.open_file(root_fd, relative, expected_mount=expected_mount))
    with os.fdopen(descriptor, "rb") as source:
        actual = os.fstat(source.fileno())
        if (not stat.S_ISREG(actual.st_mode) or actual.st_nlink != 1
                or (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino)):
            raise ValueError("snapshot file changed while scanning")
        hasher = hashlib.sha256()
        count = 0
        while chunk := source.read(1024 * 1024):
            count += len(chunk)
            if count > expected.st_size:
                raise ValueError("snapshot file grew while scanning")
            hasher.update(chunk)
        if count != expected.st_size:
            raise ValueError("snapshot file changed while scanning")
        return hasher.hexdigest()


def add_worktree(archive, root, entries):
    root_fd = paths.open_root(root)
    try:
        expected_mount = paths.mount_id(root_fd)
        for item in entries:
            info, target = paths.metadata(root_fd, item["path"], expected_mount=expected_mount)
            if (stat.S_IMODE(info.st_mode) & 0o777 != item["mode"]
                    or info.st_mtime_ns != item["mtimeNs"]):
                raise ValueError("snapshot metadata changed while creating archive")
            member = tarfile.TarInfo("tree/" + item["path"])
            member.mode = item["mode"]
            if item["type"] == "file" and stat.S_ISREG(info.st_mode):
                member.size = item["size"]
                add_checked_file(archive, item["path"], member, item["size"], item["sha256"],
                                 root_fd=root_fd, expected_mount=expected_mount)
            elif item["type"] == "dir" and stat.S_ISDIR(info.st_mode):
                member.type = tarfile.DIRTYPE
                archive.addfile(member)
            elif item["type"] == "link" and stat.S_ISLNK(info.st_mode) and target == item["target"]:
                member.type = tarfile.SYMTYPE
                member.linkname = target
                archive.addfile(member)
            else:
                raise ValueError("snapshot changed while creating archive")
    finally:
        os.close(root_fd)


def build(bot, tree, sql, destination, *, database=None, max_archive_bytes=None, check_space=None):
    limit = auth.MAX_ARCHIVE if max_archive_bytes is None else max_archive_bytes
    if type(limit) is not int or not 1 <= limit <= auth.MAX_ARCHIVE:
        raise ValueError('invalid backup archive size limit')
    tree, sql, destination = Path(tree), Path(sql), Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("refusing to overwrite an existing backup")
    if not sql.is_file() or sql.is_symlink() or sql.stat().st_size > spec.MAX_FILE:
        raise ValueError("SQL snapshot is missing or exceeds size limit")
    root = tree.resolve(strict=True)
    if root == destination.resolve().parent or root in destination.resolve().parents:
        raise ValueError("backup destination must be outside the snapshot tree")
    entries = tree_entries(tree)
    filesystem = metadata.capture(tree, entries)
    manifest = {"schema": 2, "botId": bot, "files": entries, "sqlSha256": spec.digest(sql),
                "filesystem": filesystem}
    if database is not None:
        manifest["database"] = database
    content = spec.encode(manifest)
    descriptor, temporary = tempfile.mkstemp(prefix=".t4panel-backup-", dir=destination.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            bounded = BoundedWriter(output, limit, check_space)
            with tarfile.open(fileobj=bounded, mode="w:gz", format=tarfile.PAX_FORMAT) as archive:
                info = tarfile.TarInfo("manifest.json")
                info.size = len(content)
                info.mode = 0o600
                archive.addfile(info, io.BytesIO(content))
                sql_info = archive.gettarinfo(str(sql), arcname="database.sql")
                if not sql_info.isfile():
                    raise ValueError("SQL snapshot changed while creating archive")
                add_checked_file(archive, sql, sql_info, sql_info.size, manifest["sqlSha256"])
                add_worktree(archive, tree, entries)
            output.flush()
            os.fsync(output.fileno())
        if tree_entries(tree) != entries or metadata.capture(tree, entries) != filesystem:
            raise ValueError("snapshot changed while creating archive")
        if os.stat(temporary).st_size > limit:
            raise ValueError("backup archive exceeds size limit")
        os.link(temporary, destination, follow_symlinks=False)
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        os.unlink(temporary)
    return manifest
