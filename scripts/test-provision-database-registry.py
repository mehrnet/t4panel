#!/usr/bin/env python3
"""Test fresh-install-only registry creation on an isolated runner."""
import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("provision", Path(__file__).with_name("provision-database-registry.py"))
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


class Provision(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="t4panel-registry-provision-")
        self.root = Path(self.temporary.name)
        self.path = self.root / "registry"

    def tearDown(self):
        self.temporary.cleanup()

    def test_creates_protected_empty_state_only_once(self):
        module.provision(self.path, 0)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o750)
        registry, lock = self.path / "databases.json", self.path / ".databases.lock"
        self.assertEqual(json.loads(registry.read_text()), {"schema": 1, "bindings": []})
        self.assertEqual(stat.S_IMODE(registry.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o600)
        identity = self.path / ".databases.lock-identity"
        self.assertEqual(stat.S_IMODE(identity.stat().st_mode), 0o600)
        self.assertEqual(json.loads(identity.read_text()),
                         {"schema": 1, "device": lock.stat().st_dev, "inode": lock.stat().st_ino})
        before = registry.read_bytes()
        with self.assertRaises(FileExistsError):
            module.provision(self.path, 0)
        self.assertEqual(registry.read_bytes(), before)
        registry.unlink()
        with self.assertRaises(FileExistsError):
            module.provision(self.path, 0)
        self.assertFalse(registry.exists())

    def test_refuses_symlinks_and_unsafe_parent(self):
        self.path.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(FileExistsError):
            module.provision(self.path, 0)
        self.path.unlink()
        self.root.chmod(0o777)
        with self.assertRaises(ValueError):
            module.provision(self.path, 0)
        self.assertFalse(self.path.exists())
        self.root.chmod(0o700)


if __name__ == "__main__":
    if os.geteuid() != 0 or os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("requires an isolated root GitHub Actions runner")
    unittest.main()
