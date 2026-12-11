#!/usr/bin/env python3
"""Create and restore authenticated offline snapshots in private directories."""
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

import t4panel_backup_auth as auth
import t4panel_backup_build as build
import t4panel_backup_manifest as spec
import t4panel_backup_restore as restore
import t4panel_backup_sql as sql


def create(bot, tree, database, credentials, key_path, destination, *, max_sql_bytes=None,
           max_archive_bytes=None, check_space=None):
    """The caller must fence all writers and provide a stable worktree snapshot."""
    if not isinstance(bot, str) or not spec.BOT.fullmatch(bot):
        raise ValueError("invalid bot ID")
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("backup destination already exists")
    key = auth.read_key(key_path)
    staging = Path(tempfile.mkdtemp(prefix=".t4panel-bundle-", dir=destination.parent))
    try:
        snapshot = staging / "snapshot.sql"
        archive = staging / "backup.tar.gz"
        sql.dump(database, credentials, snapshot, max_bytes=spec.MAX_FILE if max_sql_bytes is None else max_sql_bytes,
                 check_space=check_space)
        build.build(bot, tree, snapshot, archive, database=database, max_archive_bytes=max_archive_bytes,
                    check_space=check_space)
        snapshot.unlink()
        with archive.open("rb") as source:
            tag = auth.signature(source, bot, key)
        receipt = {"schema": 1, "botId": bot, "algorithm": "hmac-sha256", "tag": tag}
        with (staging / "receipt.json").open("x") as output:
            os.fchmod(output.fileno(), 0o600)
            json.dump(receipt, output, separators=(",", ":"))
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        directory = os.open(staging, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        restore.publish_new(staging, destination)
        staging = None
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return receipt
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)


def restore_bundle(bot, bundle, key_path, destination, *, check_space=None, key_bytes=None):
    bundle = Path(bundle)
    if not bundle.is_dir() or bundle.is_symlink():
        raise ValueError("backup bundle must be a real directory")
    receipt_path = bundle / "receipt.json"
    descriptor = os.open(receipt_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 4096:
            raise ValueError("unsafe backup receipt")
        receipt = json.loads(os.read(descriptor, 4097))
    finally:
        os.close(descriptor)
    if (not isinstance(receipt, dict) or set(receipt) != {"schema", "botId", "algorithm", "tag"}
            or type(receipt["schema"]) is not int or receipt["schema"] != 1
            or receipt["botId"] != bot or receipt["algorithm"] != "hmac-sha256"):
        raise ValueError("invalid backup receipt")
    key = auth.read_key(key_path) if key_bytes is None else auth.checked_key(key_bytes)
    return restore.restore(bundle / "backup.tar.gz", destination, bot, key=key, tag=receipt["tag"],
                           check_space=check_space)
