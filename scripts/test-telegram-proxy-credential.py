#!/usr/bin/env python3
"""Check real systemd credential permissions under an unprivileged user."""
import os
from pathlib import Path
import subprocess
import tempfile

from t4panel_telegram_proxy import read_key


def rejects(path):
    try:
        read_key(path)
    except (OSError, ValueError):
        return
    raise AssertionError("unsafe signing key was accepted")


def run():
    if os.geteuid() != 0:
        raise RuntimeError("credential fixture requires root")
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        key = root / "key"
        key.write_bytes(b"K" * 32)
        key.chmod(0o600)
        assert read_key(key) == b"K" * 32
        key.chmod(0o644)
        rejects(key)
        key.chmod(0o600)
        alias = root / "alias"
        alias.symlink_to(key)
        rejects(alias)
        source = str(Path(__file__).resolve().parent)
        code = ("import os; from t4panel_telegram_proxy import read_key; "
                "assert len(read_key(os.path.join(os.environ['CREDENTIALS_DIRECTORY'],'signing-key')))==32")
        result = subprocess.run(["systemd-run", "--quiet", "--pipe", "--wait", "--collect",
                                 "--property=User=nobody", "--property=Group=nogroup",
                                 "--property=LoadCredential=signing-key:" + str(key),
                                 "--setenv=PYTHONPATH=" + source, "/usr/bin/python3", "-c", code],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=False)
        if result.returncode:
            raise RuntimeError("systemd credential could not be used by the unprivileged service")
    print("Telegram bridge systemd credential checks passed")


if __name__ == "__main__":
    run()
