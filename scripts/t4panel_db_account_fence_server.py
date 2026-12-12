#!/usr/bin/env python3
"""Pin a directly connected local MariaDB process for an account fence."""
import os
from pathlib import Path
import pwd
import socket
import stat
import struct

from t4panel_backup_read_lock import socket_identity


def identity(path):
    path = Path(path)
    device, inode = socket_identity(path)
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
    try:
        connection.settimeout(3)
        connection.connect(str(path))
        pid, uid, _gid = struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    finally:
        connection.close()
    if pid <= 0 or uid not in (0, pwd.getpwnam('mysql').pw_uid) or socket_identity(path) != (device, inode):
        raise ValueError('untrusted database socket peer')
    socket_info = path.lstat()
    if socket_info.st_uid not in (0, uid):
        raise ValueError('untrusted database socket owner')
    for parent in (path.parent, *path.parent.parents):
        info = parent.lstat()
        sticky = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, uid)
                or (info.st_mode & 0o022 and not sticky)):
            raise ValueError('untrusted database socket ancestor')
    executable = Path('/proc') / str(pid) / 'exe'
    target, info = os.readlink(executable), executable.stat()
    if (Path(target).name not in ('mariadbd', 'mysqld') or not stat.S_ISREG(info.st_mode)
            or info.st_uid != 0 or info.st_mode & 0o022):
        raise ValueError('database socket peer is not a trusted MariaDB server')
    process = (Path('/proc') / str(pid) / 'stat').read_bytes()
    if len(process) > 8192 or b') ' not in process:
        raise ValueError('invalid database process identity')
    fields = process.rsplit(b') ', 1)[1].split()
    if len(fields) < 20 or not fields[19].isdigit():
        raise ValueError('invalid database process identity')
    return {'device': device, 'inode': inode, 'pid': pid, 'uid': uid,
            'start': int(fields[19]), 'executableDevice': info.st_dev, 'executableInode': info.st_ino}
