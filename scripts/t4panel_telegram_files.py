"""Translate local Bot API file paths into bot-bound download capabilities."""
import base64
import hashlib
import hmac
import os
from pathlib import Path, PurePosixPath
import re
import stat

TOKEN = re.compile(r"[1-9][0-9]{0,19}:[A-Za-z0-9_-]{20,128}\Z", re.ASCII)
PREFIX = "t4panel-file-v1"
MAX_PATH = 4096


def _parts(value):
    if not isinstance(value, str) or not value or len(value.encode()) > MAX_PATH:
        raise ValueError("invalid local file path")
    path = PurePosixPath(value)
    if path.is_absolute() or any(p in ("", ".", "..") for p in value.split("/")):
        raise ValueError("invalid local file path")
    if any("\x00" in part or len(part.encode()) > 255 for part in path.parts):
        raise ValueError("invalid local file path")
    return path.parts


def _mac(secret, token, encoded):
    return hmac.new(secret, (token + "\0" + encoded).encode(), hashlib.sha256).hexdigest()


def encode_path(secret, token, root, filename):
    """Only sign an absolute path returned for this exact bot's local state."""
    if not TOKEN.fullmatch(token) or not isinstance(filename, str):
        raise ValueError("invalid local file response")
    root = Path(root)
    if not root.is_absolute() or str(root) != os.path.realpath(root):
        raise ValueError("invalid local API root")
    prefix = str(root) + "/" + token + "/"
    if not filename.startswith(prefix):
        raise ValueError("local file is outside the bot's state")
    relative = filename[len(prefix):]
    _parts(relative)
    encoded = base64.urlsafe_b64encode(relative.encode()).rstrip(b"=").decode()
    return f"{PREFIX}/{_mac(secret, token, encoded)}/{encoded}"


def decode_path(secret, token, value):
    if not TOKEN.fullmatch(token) or not isinstance(value, str):
        raise ValueError("invalid download capability")
    parts = value.split("/")
    if len(parts) != 3 or parts[0] != PREFIX or not re.fullmatch(r"[0-9a-f]{64}", parts[1]):
        raise ValueError("invalid download capability")
    encoded = parts[2]
    if len(encoded) > MAX_PATH * 2 or not re.fullmatch(r"[A-Za-z0-9_-]+", encoded):
        raise ValueError("invalid download capability")
    if not hmac.compare_digest(_mac(secret, token, encoded), parts[1]):
        raise ValueError("invalid download capability")
    try:
        raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        relative = raw.decode("utf-8")
    except (ValueError, UnicodeError):
        raise ValueError("invalid download capability") from None
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode() != encoded:
        raise ValueError("invalid download capability")
    return _parts(relative)


def open_file(secret, token, value, root):
    """Open a signed file below the token directory without following symlinks."""
    parts = decode_path(secret, token, value)
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        for component in (token, *parts[:-1]):
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                            dir_fd=directory)
            os.close(directory)
            directory = child
        file = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                       dir_fd=directory)
        if not stat.S_ISREG(os.fstat(file).st_mode):
            os.close(file)
            raise ValueError("download target is not a regular file")
        return file
    finally:
        os.close(directory)
