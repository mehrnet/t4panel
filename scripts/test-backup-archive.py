#!/usr/bin/env python3
"""Exercise offline recovery archive integrity and path isolation in CI."""
import io
import json
import os
import ctypes
from pathlib import Path
import tarfile
import tempfile
from unittest.mock import patch

import t4panel_backup_build as build
import t4panel_backup_auth as auth
import t4panel_backup_manifest as spec
import t4panel_backup_paths as paths
import t4panel_backup_restore as restore


BOT = "8863203143"


def expect_rejected(callback):
    try:
        callback()
    except (ValueError, FileExistsError, OSError):
        return
    raise AssertionError("unsafe backup was accepted")


def check_malicious_manifest(manifest):
    bad = dict(manifest)
    for path in ("../escape", "/etc/passwd", "dir/../../escape", "a//b"):
        bad["files"] = [{"path": path, "type": "dir", "mode": 0o755}]
        expect_rejected(lambda: spec.validate(bad))
    bad["files"] = [{"path": "link", "type": "link", "mode": 0o777,
                     "target": "../outside"}]
    expect_rejected(lambda: spec.validate(bad))
    bad["files"] = [{"path": "link", "type": "link", "mode": 0o777, "target": "x"},
                    {"path": "link/file", "type": "dir", "mode": 0o755}]
    expect_rejected(lambda: spec.validate(bad))


def check_snapshot_changes(tree, sql, root):
    original = build.add_worktree

    def add_then_mutate(archive, path, entries):
        original(archive, path, entries)
        (tree / "late.txt").write_text("changed during backup")

    with patch.object(build, "add_worktree", side_effect=add_then_mutate):
        expect_rejected(lambda: build.build(BOT, tree, sql, root / "mutated.tar.gz"))
    assert not (root / "mutated.tar.gz").exists()
    (tree / "late.txt").unlink()

    def alter_before_archive(archive, path, entries):
        (tree / "config.php").write_text("changed after manifest")
        original(archive, path, entries)

    with patch.object(build, "add_worktree", side_effect=alter_before_archive):
        expect_rejected(lambda: build.build(BOT, tree, sql, root / "changed.tar.gz"))
    assert not (root / "changed.tar.gz").exists()


def check_unreadable_tree(tree, sql, root):
    if os.geteuid() == 0:
        return
    restricted = tree / "restricted"
    restricted.mkdir()
    (restricted / "secret").write_text("must not be silently omitted")
    restricted.chmod(0)
    try:
        expect_rejected(lambda: build.build(BOT, tree, sql, root / "incomplete.tar.gz"))
        assert not (root / "incomplete.tar.gz").exists()
    finally:
        restricted.chmod(0o700)


def check_symlink_race(tree, root):
    private = tree / "private"
    private.mkdir()
    (private / "file").write_text("inside")
    outside = root / "outside"
    outside.mkdir()
    (outside / "file").write_text("peer secret")
    root_fd = paths.open_root(tree)
    try:
        private.rename(tree / "private-old")
        private.symlink_to(outside, target_is_directory=True)
        expect_rejected(lambda: paths.open_file(root_fd, "private/file"))
        private.unlink()
        (tree / "private-old").rename(private)
        descriptor = paths.open_file(root_fd, "private/file")
        try:
            assert os.read(descriptor, 32) == b"inside"
        finally:
            os.close(descriptor)
    finally:
        os.close(root_fd)


def check_growing_file(tree):
    root_fd = paths.open_root(tree)
    try:
        expected, _ = paths.metadata(root_fd, "config.php")
        original_open = paths.open_file

        def append_after_open(descriptor, path):
            result = original_open(descriptor, path)
            with (tree / "config.php").open("a") as output:
                output.write("growing")
            return result

        with patch.object(paths, "open_file", side_effect=append_after_open):
            expect_rejected(lambda: build.digest_entry(root_fd, "config.php", expected))
    finally:
        os.close(root_fd)


def check_sql_symlink_swap(tree, sql, root):
    secret = root / 'unrelated-secret.sql'
    secret.write_text('private fixture')
    saved = root / 'original-snapshot.sql'
    destination = root / 'sql-symlink-race.tar.gz'
    libc = ctypes.CDLL(None, use_errno=True)
    libc.inotify_init1.argtypes = (ctypes.c_int,)
    libc.inotify_add_watch.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32)
    watcher = libc.inotify_init1(os.O_CLOEXEC | os.O_NONBLOCK)
    if watcher < 0:
        raise OSError(ctypes.get_errno(), 'cannot watch synthetic secret')
    if libc.inotify_add_watch(watcher, os.fsencode(secret), 0x20) < 0:
        code = ctypes.get_errno()
        os.close(watcher)
        raise OSError(code, 'cannot watch synthetic secret')
    original = build.tree_entries

    def replace_after_scan(path):
        result = original(path)
        sql.rename(saved)
        sql.symlink_to(secret)
        return result

    try:
        with patch.object(build, 'tree_entries', side_effect=replace_after_scan):
            expect_rejected(lambda: build.build(BOT, tree, sql, destination))
        try:
            events = os.read(watcher, 4096)
        except BlockingIOError:
            events = b''
        assert not events, 'SQL symlink swap opened an unrelated file'
        assert not destination.exists() and not list(root.glob('.t4panel-backup-*'))
    finally:
        os.close(watcher)
        if sql.is_symlink():
            sql.unlink()
        if saved.exists():
            saved.rename(sql)


def check_restore_durability(archive, root):
    original_sync = os.fsync
    observed = []

    def track_sync(fd):
        observed.append(os.fstat(fd).st_mode)
        original_sync(fd)

    with patch.object(restore.os, "fsync", side_effect=track_sync):
        restore.restore(archive, root / "durable", BOT)
    import stat
    assert any(stat.S_ISREG(mode) for mode in observed)
    assert sum(stat.S_ISDIR(mode) for mode in observed) >= 3

    with patch.object(restore.os, "fsync", side_effect=OSError("injected sync failure")):
        expect_rejected(lambda: restore.restore(archive, root / "sync-failed", BOT))
    assert not (root / "sync-failed").exists()

    original_directory_sync = restore.sync_directory

    def fail_parent(path):
        if path == root:
            raise OSError("injected parent sync failure")
        original_directory_sync(path)

    with patch.object(restore, "sync_directory", side_effect=fail_parent):
        try:
            restore.restore(archive, root / "published-uncertain", BOT)
        except OSError as error:
            assert "was published" in str(error) and "durability is unknown" in str(error)
        else:
            raise AssertionError("restore hid a destination sync failure")
    assert (root / "published-uncertain/tree/config.php").is_file()


def check_bounded_output():
    target = io.BytesIO()
    writer = build.BoundedWriter(target, 3)
    assert writer.write(b"abc") == 3
    expect_rejected(lambda: writer.write(b"d"))
    assert target.getvalue() == b"abc" and writer.tell() == 3


def check_restricted_staging_cleanup(root, sql):
    tree = root / "cleanup-tree"
    restricted = tree / "restricted"
    restricted.mkdir(parents=True)
    (restricted / "secret").write_text("private")
    restricted.chmod(0o500)
    try:
        archive = root / "cleanup.tar.gz"
        build.build(BOT, tree, sql, archive)
        original_directory_sync = restore.sync_directory

        def fail_before_publish(path):
            if path.name.startswith(".t4panel-restore-"):
                raise OSError("injected staging sync failure")
            original_directory_sync(path)

        with patch.object(restore, "sync_directory", side_effect=fail_before_publish):
            expect_rejected(lambda: restore.restore(archive, root / "cleanup-output", BOT))
        assert not (root / "cleanup-output").exists()
        assert not list(root.glob(".t4panel-restore-*"))
    finally:
        restricted.chmod(0o700)


def run():
    check_bounded_output()
    with tempfile.TemporaryDirectory(prefix="t4panel-backup-") as temporary:
        root = Path(temporary)
        tree = root / "tree"
        (tree / ".git").mkdir(parents=True)
        (tree / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        (tree / "config.php").write_text("private test config\n")
        (tree / "read-only.php").write_text("read-only fixture\n")
        (tree / "read-only.php").chmod(0o400)
        (tree / "link").symlink_to("config.php")
        timestamp = 1700000000123456789
        for path in (tree / ".git", tree / "config.php", tree / "link"):
            os.utime(path, ns=(timestamp, timestamp), follow_symlinks=False)
        sql = root / "snapshot.sql"
        sql.write_text("CREATE TABLE fixture (id INT);\nINSERT INTO fixture VALUES (1);\n")
        check_restricted_staging_cleanup(root, sql)
        archive = root / "backup.tar.gz"
        manifest = build.build(BOT, tree, sql, archive)
        with patch.object(auth, "MAX_ARCHIVE", 1):
            expect_rejected(lambda: build.build(BOT, tree, sql, root / "oversized-build.tar.gz"))
        assert not (root / "oversized-build.tar.gz").exists()
        with patch.object(spec, "MAX_TOTAL", 1):
            expect_rejected(lambda: build.build(BOT, tree, sql, root / "over-quota.tar.gz"))
        assert not (root / "over-quota.tar.gz").exists()
        key_path = root / "backup.key"
        key_path.write_bytes(b"a" * 32)
        key_path.chmod(0o600)
        key = auth.read_key(key_path)
        with archive.open("rb") as source:
            tag = auth.signature(source, BOT, key)
        size = archive.stat().st_size
        with patch.object(auth, "MAX_ARCHIVE", size):
            with archive.open("rb") as source:
                assert auth.signature(source, BOT, key) == tag
            restore.restore(archive, root / "at-limit", BOT, key=key, tag=tag)
        with patch.object(auth, "MAX_ARCHIVE", size - 1):
            with archive.open("rb") as source:
                expect_rejected(lambda: auth.signature(source, BOT, key))
            expect_rejected(lambda: restore.restore(archive, root / "oversized", BOT, key=key, tag=tag))
            assert not (root / "oversized").exists()
        mutable_archive = root / "mutable.tar.gz"
        mutable_archive.write_bytes(archive.read_bytes())
        copy_verified = auth.copy_authenticated

        def mutate_after_copy(*args):
            copy_verified(*args)
            mutable_archive.write_bytes(b"replaced after verification")

        with patch.object(auth, "copy_authenticated", side_effect=mutate_after_copy):
            restore.restore(mutable_archive, root / "stable-copy", BOT, key=key, tag=tag)
        assert (root / "stable-copy/tree/config.php").read_text() == "private test config\n"
        restored_signed = root / "restored-signed"
        restore.restore(archive, restored_signed, BOT, key=key, tag=tag)
        expect_rejected(lambda: restore.restore(archive, root / "bad-tag", BOT,
                                               key=key, tag="0" * 64))
        expect_rejected(lambda: restore.restore(archive, root / "wrong-key", BOT,
                                               key=b"b" * 32, tag=tag))
        expect_rejected(lambda: restore.restore(archive, root / "wrong-signed-bot", "8973044179",
                                               key=key, tag=tag))
        key_path.chmod(0o644)
        expect_rejected(lambda: auth.read_key(key_path))
        key_path.chmod(0o600)
        key_link = root / "key-link"
        key_link.symlink_to(key_path)
        expect_rejected(lambda: auth.read_key(key_link))
        assert archive.stat().st_mode & 0o777 == 0o600
        check_malicious_manifest(manifest)
        expect_rejected(lambda: restore.restore(archive, root / "wrong", "8973044179"))
        restored = root / "restored"
        restore.restore(archive, restored, BOT)
        assert (restored / "tree/.git/HEAD").read_text() == (tree / ".git/HEAD").read_text()
        assert (restored / "tree/config.php").read_text() == (tree / "config.php").read_text()
        assert (restored / "tree/read-only.php").stat().st_mode & 0o777 == 0o400
        assert (restored / "tree/read-only.php").read_text() == "read-only fixture\n"
        assert (restored / "tree/link").readlink().as_posix() == "config.php"
        for path in (restored / "tree/.git", restored / "tree/config.php", restored / "tree/link"):
            assert path.lstat().st_mtime_ns == timestamp
        assert (restored / "database.sql").read_text() == sql.read_text()
        check_restore_durability(archive, root)
        check_symlink_race(tree, root)
        check_sql_symlink_swap(tree, sql, root)
        check_unreadable_tree(tree, sql, root)
        check_growing_file(tree)
        check_snapshot_changes(tree, sql, root)
        expect_rejected(lambda: restore.restore(archive, restored, BOT))
        racing = root / "concurrent"
        racing.mkdir()
        (racing / "keep").write_text("existing")
        staged = root / "staged"
        staged.mkdir()
        expect_rejected(lambda: restore.publish_new(staged, racing))
        assert (racing / "keep").read_text() == "existing" and staged.is_dir()
        broken = root / "broken.tar.gz"
        with tarfile.open(archive, "r:gz") as source, tarfile.open(broken, "w:gz") as target:
            for item in source:
                content = source.extractfile(item) if item.isfile() else None
                if item.name == "database.sql":
                    item.size = 3
                    content = io.BytesIO(b"bad")
                target.addfile(item, content)
        expect_rejected(lambda: restore.restore(broken, root / "broken-output", BOT))
        assert not (root / "broken-output").exists()


if __name__ == "__main__":
    run()
    print("offline backup integrity, scoped restore and unsafe paths passed")
