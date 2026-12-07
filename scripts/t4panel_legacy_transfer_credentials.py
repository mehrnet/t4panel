#!/usr/bin/env python3
"""Load pinned-transfer TLS credentials from protected root-owned files."""
import os
from pathlib import Path
import ssl
import stat

from t4panel_telegram_install_paths import DIR, private_root

MAX_CREDENTIAL = 1024 * 1024


def open_credential(path):
    path = Path(path)
    if not path.is_absolute() or path.name in ('', '.', '..'):
        raise ValueError('invalid TLS credential path')
    parent = private_root(path.parent, 0)
    directory = os.open(parent, DIR)
    try:
        parent_info = os.fstat(directory)
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_dev != parent_info.st_dev
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600
                    or not 1 <= info.st_size <= MAX_CREDENTIAL):
                raise ValueError('unsafe TLS credential')
            return fd, signature(info)
        except BaseException:
            os.close(fd)
            raise
    finally:
        os.close(directory)


def signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def tls_context(ca, certificate, private_key, *, server):
    """Use a private CA, mandatory peer certificates and pinned file descriptors."""
    files = []
    try:
        for path in (ca, certificate, private_key):
            files.append(open_credential(path))
        ca_fd, cert_fd, key_fd = (item[0] for item in files)
        ca_bytes = os.read(ca_fd, MAX_CREDENTIAL + 1)
        if len(ca_bytes) != os.fstat(ca_fd).st_size:
            raise ValueError('TLS CA changed while loading')
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_verify_locations(cadata=ca_bytes.decode('ascii'))
        context.load_cert_chain(f'/proc/self/fd/{cert_fd}', f'/proc/self/fd/{key_fd}', password='')
        context.verify_mode = ssl.CERT_REQUIRED
        if any(signature(os.fstat(fd)) != before for fd, before in files):
            raise ValueError('TLS credential changed while loading')
        return context
    finally:
        for fd, _before in files:
            os.close(fd)
