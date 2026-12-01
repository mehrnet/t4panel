#!/usr/bin/env python3
"""Build an offline recovery archive from an already-fenced bot snapshot."""
import hashlib
import io
import os
from pathlib import Path
import stat
import tarfile
import tempfile

import t4panel_backup_manifest as spec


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


def reject_walk_error(error):
    raise ValueError("cannot enumerate the complete snapshot tree") from error


def add_checked_file(archive, path, info, size, expected_hash):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as source:
        metadata = os.fstat(source.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1 or metadata.st_size != size:
            raise ValueError("snapshot file changed while creating archive")
        reader = DigestReader(source)
        archive.addfile(info, reader)
        if reader.size != size or reader.hasher.hexdigest() != expected_hash:
            raise ValueError("snapshot file changed while creating archive")


def tree_entries(root):
    root = Path(root)
    if not root.is_dir() or root.is_symlink():
        raise ValueError("snapshot worktree must be a real directory")
    entries = []
    for current, dirs, files in os.walk(root, followlinks=False, onerror=reject_walk_error):
        for name in sorted(dirs + files):
            path = Path(current) / name
            relative = path.relative_to(root).as_posix()
            info = path.lstat()
            mode = stat.S_IMODE(info.st_mode) & 0o777
            record = {"path": spec.safe_path(relative), "mode": mode, "mtimeNs": info.st_mtime_ns}
            if stat.S_ISLNK(info.st_mode):
                record.update(type="link", target=spec.safe_link(relative, os.readlink(path)))
            elif stat.S_ISDIR(info.st_mode):
                record.update(type="dir")
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                if info.st_size > spec.MAX_FILE:
                    raise ValueError("snapshot file exceeds size limit")
                record.update(type="file", size=info.st_size, sha256=spec.digest(path))
            else:
                raise ValueError("unsupported snapshot file type or hard link")
            entries.append(record)
            if len(entries) > spec.MAX_FILES:
                raise ValueError("snapshot has too many files")
    return sorted(entries, key=lambda item: item["path"])


def add_worktree(archive, root, entries):
    for item in entries:
        path = root / item["path"]
        info = archive.gettarinfo(str(path), arcname="tree/" + item["path"])
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        if stat.S_IMODE(path.lstat().st_mode) & 0o777 != item["mode"]:
            raise ValueError("snapshot permissions changed while creating archive")
        if item["type"] == "file":
            if not info.isfile() or info.size != item["size"]:
                raise ValueError("snapshot changed while creating archive")
            add_checked_file(archive, path, info, item["size"], item["sha256"])
        elif item["type"] == "dir" and info.isdir():
            archive.addfile(info)
        elif item["type"] == "link" and info.issym() and info.linkname == item["target"]:
            archive.addfile(info)
        else:
            raise ValueError("snapshot changed while creating archive")


def build(bot, tree, sql, destination, *, database=None):
    tree, sql, destination = Path(tree), Path(sql), Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("refusing to overwrite an existing backup")
    if not sql.is_file() or sql.is_symlink() or sql.stat().st_size > spec.MAX_FILE:
        raise ValueError("SQL snapshot is missing or exceeds size limit")
    root = tree.resolve(strict=True)
    if root == destination.resolve().parent or root in destination.resolve().parents:
        raise ValueError("backup destination must be outside the snapshot tree")
    entries = tree_entries(tree)
    manifest = {"schema": 1, "botId": bot, "files": entries, "sqlSha256": spec.digest(sql)}
    if database is not None:
        manifest["database"] = database
    content = spec.encode(manifest)
    descriptor, temporary = tempfile.mkstemp(prefix=".t4panel-backup-", dir=destination.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            with tarfile.open(fileobj=output, mode="w:gz", format=tarfile.PAX_FORMAT) as archive:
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
        if tree_entries(tree) != entries:
            raise ValueError("snapshot changed while creating archive")
        os.link(temporary, destination, follow_symlinks=False)
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        os.unlink(temporary)
    return manifest
