#!/usr/bin/env python3
"""Create a bounded MariaDB dump from an already-quiesced database."""
import os
from pathlib import Path
import re
import resource
import signal
import stat
import subprocess
import tempfile

import t4panel_backup_manifest as spec


DATABASE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_$]{0,63}$")
MAX_TIMEOUT = 3600


def checked_credentials(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_size > 16384):
            raise ValueError("unsafe database credentials file")
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def dump(database, credentials, destination, timeout=300, max_bytes=spec.MAX_FILE):
    """The caller must fence all application and external database writers first."""
    if (not isinstance(database, str) or not DATABASE.fullmatch(database)
            or type(timeout) is not int or not 1 <= timeout <= MAX_TIMEOUT
            or type(max_bytes) is not int or not 1 <= max_bytes <= spec.MAX_FILE):
        raise ValueError("invalid database snapshot parameters")
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("refusing to overwrite an existing SQL snapshot")
    credentials_fd = checked_credentials(credentials)
    temporary = None
    try:
        output_fd, temporary = tempfile.mkstemp(prefix=".t4panel-sql-", dir=destination.parent)
        os.fchmod(output_fd, 0o600)

        def restrict_output():
            resource.setrlimit(resource.RLIMIT_FSIZE, (max_bytes, max_bytes))

        args = ["mariadb-dump", f"--defaults-file=/proc/self/fd/{credentials_fd}",
                "--single-transaction", "--skip-lock-tables", "--quick", "--hex-blob",
                "--routines", "--events", "--triggers", "--", database]
        with os.fdopen(output_fd, "wb") as output, tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=output, stderr=errors,
                                       pass_fds=(credentials_fd,), start_new_session=True,
                                       preexec_fn=restrict_output)
            try:
                status = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired as error:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                raise TimeoutError("database snapshot timed out") from error
            if status != 0:
                raise RuntimeError("database snapshot command failed")
            output.flush()
            os.fsync(output.fileno())
        size = os.stat(temporary).st_size
        if size == 0 or size >= max_bytes:
            raise ValueError("database snapshot is empty or exceeds its size limit")
        os.link(temporary, destination, follow_symlinks=False)
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        os.close(credentials_fd)
        if temporary is not None:
            os.unlink(temporary)
