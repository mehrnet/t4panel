#!/usr/bin/env python3
"""Exercise bot-bound local file capabilities and filesystem traversal guards."""
import os
from pathlib import Path
import tempfile

from t4panel_telegram_files import decode_path, encode_path, open_file

KEY = b"test-key-32-bytes-long-123456789"[:32]
BOT = "8863203143:" + "A" * 32
PEER = "8973044179:" + "B" * 32


def rejects(action):
    try:
        value = action()
        if isinstance(value, int):
            os.close(value)
    except (OSError, ValueError):
        return
    raise AssertionError("unsafe file capability was accepted")


def run():
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        (root / BOT / "photos").mkdir(parents=True)
        (root / PEER / "photos").mkdir(parents=True)
        photo = root / BOT / "photos" / "file_1.jpg"
        photo.write_bytes(b"synthetic-photo")
        (root / PEER / "photos" / "file_1.jpg").write_bytes(b"peer-photo")
        capability = encode_path(KEY, BOT, root, str(photo))
        assert decode_path(KEY, BOT, capability) == ("photos", "file_1.jpg")
        with os.fdopen(open_file(KEY, BOT, capability, root), "rb") as source:
            assert source.read() == b"synthetic-photo"
        rejects(lambda: open_file(KEY, PEER, capability, root))
        rejects(lambda: open_file(b"x" * 32, BOT, capability, root))
        rejects(lambda: open_file(KEY, BOT, capability + "A", root))
        rejects(lambda: encode_path(KEY, BOT, root, str(root / PEER / "photos" / "file_1.jpg")))
        rejects(lambda: encode_path(KEY, BOT, root, str(root / BOT) + "/../" + PEER + "/photos/file_1.jpg"))
        rejects(lambda: encode_path(KEY, BOT, root, str(root / BOT) + "/photos//file_1.jpg"))
        photo.unlink()
        photo.symlink_to(root / PEER / "photos" / "file_1.jpg")
        rejects(lambda: open_file(KEY, BOT, capability, root))
        photo.unlink()
        (root / BOT / "photos").rmdir()
        (root / BOT / "photos").symlink_to(root / PEER / "photos", target_is_directory=True)
        rejects(lambda: open_file(KEY, BOT, capability, root))
    print("Telegram local file capability checks passed")


if __name__ == "__main__":
    run()
