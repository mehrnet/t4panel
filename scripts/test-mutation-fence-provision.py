#!/usr/bin/env python3
"""Exercise mutation fence provisioning in a disposable root-owned directory."""
import importlib.util
import os
from pathlib import Path
import tempfile


SOURCE = Path(__file__).with_name("provision-mutation-fence.py")
SPEC = importlib.util.spec_from_file_location("provision_mutation_fence", SOURCE)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)
BOT = "8863203143"


def run():
    with tempfile.TemporaryDirectory(prefix="t4panel-fence-") as temporary:
        root = Path(temporary) / "locks"
        assert module.provision(BOT, root, "root")["created"] is True
        assert module.provision(BOT, root, "root")["created"] is False
        lock = root / f"{BOT}.lock"
        inode = lock.stat().st_ino
        assert lock.stat().st_mode & 0o777 == 0o640
        assert module.provision("8973044179", root, "root")["created"] is True
        assert lock.stat().st_ino == inode
        lock.chmod(0o666)
        try:
            module.provision(BOT, root, "root")
        except ValueError:
            pass
        else:
            raise AssertionError("unsafe lock was accepted")
        assert lock.stat().st_mode & 0o777 == 0o666
        lock.unlink()
        lock.symlink_to(root / "8973044179.lock")
        try:
            module.provision(BOT, root, "root")
        except OSError:
            pass
        else:
            raise AssertionError("symlink lock was accepted")
        try:
            module.provision("1234567890", root, "root")
        except ValueError:
            pass
        else:
            raise AssertionError("unapproved bot was accepted")
        sealed_root = Path(temporary) / "sealed"
        assert module.provision(BOT, sealed_root, "root", sealed=True)["created"] is True
        assert module.provision(BOT, sealed_root, "root", sealed=True)["created"] is False
        sealed_lock = sealed_root / f"{BOT}.lock"
        old = sealed_root / "old.lock"
        sealed_lock.rename(old)
        sealed_lock.touch(mode=0o640)
        try:
            module.provision(BOT, sealed_root, "root", sealed=True)
        except ValueError:
            pass
        else:
            raise AssertionError("replacement lock was accepted")
        sealed_lock.unlink()
        old.rename(sealed_lock)
        (sealed_root / f"{BOT}.seal").unlink()
        try:
            module.provision(BOT, sealed_root, "root", sealed=True)
        except FileNotFoundError:
            pass
        else:
            raise AssertionError("missing seal was recreated")


if __name__ == "__main__":
    run()
    print("pilot mutation fence provisioning and unsafe lock rejection passed")
