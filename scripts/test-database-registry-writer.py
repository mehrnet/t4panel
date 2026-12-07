#!/usr/bin/env python3
"""Exercise the uninstalled single-bot registry writer on isolated files."""
import fcntl
import json
import os
from pathlib import Path
import tempfile
import unittest

from t4panel_database_registry_writer import update
import t4panel_mutation_fence_seal as fence_seal

FIRST, PEER = "8863203143", "8973044179"


def binding(bot, name):
    return {"botId": bot, "socket": "/run/mysql.sock", "database": name,
            "username": name, "password": "synthetic", "writable": True}


class RegistryWriter(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="t4panel-registry-writer-")
        self.root = Path(self.temporary.name)
        self.config = self.root / "config"
        self.config.mkdir(mode=0o700)
        self.fences = self.root / "fences"
        self.fences.mkdir(mode=0o700)
        for bot in (FIRST, PEER):
            lock = self.fences / f"{bot}.lock"
            lock.touch(mode=0o640)
            directory = os.open(self.fences, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fence_seal.create(directory, bot, lock.stat(), 0)
            finally:
                os.close(directory)
        lock = self.config / ".databases.lock"
        lock.touch(mode=0o600)
        info = lock.stat()
        identity = self.config / ".databases.lock-identity"
        identity.write_text(json.dumps({"schema": 1, "device": info.st_dev, "inode": info.st_ino}))
        identity.chmod(0o600)
        self.path = self.config / "databases.json"
        self.write({"schema": 1, "bindings": []})

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, data):
        self.path.write_text(json.dumps(data))
        self.path.chmod(0o640)

    def change(self, bot, old, new):
        return update(bot, old, new, path=self.path, fences=self.fences)

    def read(self):
        return json.loads(self.path.read_text())["bindings"]

    def test_compare_and_swap_preserves_peers_and_rejects_duplicates(self):
        first, peer = binding(FIRST, "first"), binding(PEER, "peer")
        self.assertTrue(self.change(FIRST, None, first))
        self.assertTrue(self.change(PEER, None, peer))
        self.assertFalse(self.change(FIRST, first, first))
        with self.assertRaises(ValueError):
            self.change(FIRST, None, first)
        with self.assertRaises(ValueError):
            self.change(FIRST, first, {**first, "database": "peer"})
        with self.assertRaises(ValueError):
            self.change(FIRST, first, peer)
        with self.assertRaises(ValueError):
            self.change("123456789", None, binding("123456789", "third"))
        self.assertEqual(self.read(), [first, peer])
        modified = {**first, "writable": False}
        self.assertTrue(self.change(FIRST, first, modified))
        self.assertEqual(self.read(), [modified, peer])
        self.assertTrue(self.change(FIRST, modified, None))
        self.assertEqual(self.read(), [peer])

    def test_locks_and_unsafe_files_fail_closed(self):
        first = binding(FIRST, "first")
        for path in (self.config / ".databases.lock", self.fences / f"{FIRST}.lock"):
            with path.open("r") as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaises(BlockingIOError):
                    self.change(FIRST, None, first)
            self.assertEqual(self.read(), [])
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.change(FIRST, None, first)
        self.path.chmod(0o640)
        os.link(self.path, self.config / "extra")
        with self.assertRaises(ValueError):
            self.change(FIRST, None, first)
        (self.config / "extra").unlink()
        self.path.unlink()
        self.path.symlink_to("missing")
        with self.assertRaises(OSError):
            self.change(FIRST, None, first)
        self.path.unlink()
        self.write({"schema": 1, "bindings": [first, first]})
        with self.assertRaises(ValueError):
            self.change(FIRST, first, None)

    def test_malformed_and_duplicate_keys_never_publish(self):
        for content in ('{"schema":1,"schema":1,"bindings":[]}',
                        '{"schema":true,"bindings":[]}',
                        '{"schema":1,"bindings":[],"unknown":1}'):
            self.path.write_text(content)
            self.path.chmod(0o640)
            with self.assertRaises(ValueError):
                self.change(FIRST, None, binding(FIRST, "first"))
            self.assertEqual(self.path.read_text(), content)

    def test_replaced_or_untrusted_lock_identity_fails_closed(self):
        lock = self.config / ".databases.lock"
        old = self.config / ".old-lock"
        lock.rename(old)
        lock.touch(mode=0o600)
        with self.assertRaises(ValueError):
            self.change(FIRST, None, binding(FIRST, "first"))
        lock.unlink()
        old.rename(lock)
        identity = self.config / ".databases.lock-identity"
        identity.chmod(0o644)
        with self.assertRaises(ValueError):
            self.change(FIRST, None, binding(FIRST, "first"))
        identity.chmod(0o600)
        saved = self.config / ".old-identity"
        identity.rename(saved)
        identity.symlink_to(saved.name)
        with self.assertRaises(OSError):
            self.change(FIRST, None, binding(FIRST, "first"))
        identity.unlink()
        saved.rename(identity)
        self.assertTrue(self.change(FIRST, None, binding(FIRST, "first")))


if __name__ == "__main__":
    if os.geteuid() != 0 or os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("requires an isolated root GitHub Actions runner")
    unittest.main()
