#!/usr/bin/env python3
"""Exercise adoption of existing mutation locks on an isolated runner."""
import fcntl
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


adoption = load("adoption", "adopt-mutation-fence.py")
provision = load("provision", "provision-mutation-fence.py")
FIRST, PEER = "8863203143", "8973044179"


class AdoptFence(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="t4panel-adopt-fence-")
        self.root = Path(self.temporary.name) / "locks"
        for bot in (FIRST, PEER):
            provision.provision(bot, self.root, "root")
        self.lock = self.root / f"{FIRST}.lock"
        self.info = self.lock.stat()

    def tearDown(self):
        self.temporary.cleanup()

    def adopt(self, bot=FIRST, device=None, inode=None):
        return adoption.adopt(bot, self.info.st_dev if device is None else device,
                              self.info.st_ino if inode is None else inode, self.root, "root")

    def test_existing_lock_is_sealed_only_after_its_writers_drain(self):
        with self.lock.open("r") as held:
            fcntl.flock(held, fcntl.LOCK_SH | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                self.adopt()
            self.assertFalse((self.root / f"{FIRST}.seal").exists())
            peer = (self.root / f"{PEER}.lock").stat()
            self.assertTrue(self.adopt(PEER, peer.st_dev, peer.st_ino)["created"])
        self.assertTrue(self.adopt()["created"])
        self.assertFalse(self.adopt()["created"])
        self.assertEqual(self.lock.stat().st_ino, self.info.st_ino)
        provision.provision(FIRST, self.root, "root", sealed=True)
        provision.provision(PEER, self.root, "root", sealed=True)

    def test_bad_identity_and_unsafe_locks_do_not_create_seals(self):
        for args in ((FIRST, self.info.st_dev + 1, self.info.st_ino),
                     (FIRST, self.info.st_dev, self.info.st_ino + 1),
                     ("123456789", self.info.st_dev, self.info.st_ino)):
            with self.assertRaises(ValueError):
                self.adopt(*args)
        self.lock.chmod(0o666)
        with self.assertRaises(ValueError):
            self.adopt()
        self.lock.chmod(0o640)
        hardlink = self.root / "extra"
        os.link(self.lock, hardlink)
        with self.assertRaises(ValueError):
            self.adopt()
        hardlink.unlink()
        self.lock.unlink()
        self.lock.symlink_to(self.root / f"{PEER}.lock")
        with self.assertRaises(OSError):
            self.adopt()
        self.assertFalse((self.root / f"{FIRST}.seal").exists())

    def test_partial_or_mismatched_seals_are_never_reinitialized(self):
        marker = self.root / f"{FIRST}.seal"
        marker.write_text("partial")
        marker.chmod(0o640)
        with self.assertRaises(ValueError):
            self.adopt()
        self.assertEqual(marker.read_text(), "partial")
        marker.unlink()
        marker.symlink_to(self.root / f"{PEER}.lock")
        with self.assertRaises(OSError):
            self.adopt()
        marker.unlink()
        self.adopt()
        old = self.root / "old.lock"
        self.lock.rename(old)
        self.lock.touch(mode=0o640)
        with self.assertRaises(ValueError):
            self.adopt()
        self.assertTrue(marker.exists())

    def test_replacement_during_creation_is_not_reported_as_success(self):
        create = adoption.seal.create

        def replaced(parent, bot, info, group):
            self.lock.rename(self.root / "old.lock")
            self.lock.touch(mode=0o640)
            create(parent, bot, info, group)

        with mock.patch.object(adoption.seal, "create", side_effect=replaced):
            with self.assertRaises(ValueError):
                self.adopt()
        with self.assertRaises(ValueError):
            self.adopt()


if __name__ == "__main__":
    if os.geteuid() != 0 or os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("requires an isolated root GitHub Actions runner")
    unittest.main()
