#!/usr/bin/env python3
"""Copy only the bounded, authenticated components of an offline recovery set."""
import os
from pathlib import Path
import stat

from t4panel_legacy_transfer_credentials import signature
from t4panel_recovery_inbox_stages import files
from t4panel_telegram_install_paths import private_root
from t4panel_update_snapshot import _sync


def copy_file(source, destination, limit):
    descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        before = os.fstat(descriptor)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != 0 or before.st_nlink != 1
                or stat.S_IMODE(before.st_mode) != 0o600 or before.st_size > limit):
            raise ValueError('unsafe recovery component')
        output = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            with os.fdopen(output, 'wb', closefd=False) as target:
                while chunk := os.read(descriptor, 1024 * 1024):
                    target.write(chunk)
                    if target.tell() > limit:
                        raise ValueError('recovery component exceeds its limit')
                target.flush()
                os.fsync(output)
            after = os.fstat(descriptor)
            named = os.stat(source, follow_symlinks=False)
            if (signature(before) != signature(after) or signature(after) != signature(named)
                    or os.fstat(output).st_size != before.st_size):
                raise ValueError('recovery component changed while copying')
        finally:
            os.close(output)
    finally:
        os.close(descriptor)


def copy_layout(source, destination, layout):
    source = private_root(Path(source), 0)
    destination = private_root(Path(destination), 0)
    if sorted(os.listdir(source)) != sorted(layout):
        raise ValueError('unexpected recovery source contents')
    for name, spec in layout.items():
        if isinstance(spec, dict):
            (destination / name).mkdir(mode=0o700)
            copy_layout(source / name, destination / name, spec)
        else:
            copy_file(source / name, destination / name, spec)
    _sync(destination)


def copy_set(source, destination, bot):
    copy_layout(source, destination, files(bot))
