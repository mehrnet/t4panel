#!/usr/bin/env python3
"""Provision a name-constrained local Telegram proxy CA and renew its leaf."""
import argparse
import fcntl
import grp
import os
from pathlib import Path
import stat
import subprocess
import tempfile

RENEW_BEFORE = 30 * 24 * 60 * 60


def command(*args, check=True):
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if check and result.returncode:
        raise RuntimeError("certificate operation failed")
    return result


def trusted(path, mode, gid=0):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != gid
            or stat.S_IMODE(info.st_mode) != mode or info.st_nlink != 1):
        raise ValueError("unsafe certificate file")


def directory(path, mode, gid=0):
    try:
        path.mkdir(mode=mode)
        os.chown(path, 0, gid)
        os.chmod(path, mode)
    except FileExistsError:
        pass
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_gid != gid
            or stat.S_IMODE(info.st_mode) != mode or os.path.realpath(path) != str(path)):
        raise ValueError("unsafe certificate directory")


def create_ca(base, private):
    cert, key = base / "ca.crt", private / "ca.key"
    if cert.exists() or cert.is_symlink() or key.exists() or key.is_symlink():
        trusted(cert, 0o644)
        trusted(key, 0o600)
        return
    with tempfile.TemporaryDirectory(dir=private, prefix=".ca-") as name:
        temp = Path(name)
        command("openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-nodes", "-days", "3650", "-subj", "/CN=t4panel local Telegram API CA",
                "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
                "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                "-addext", "nameConstraints=critical,permitted;DNS:api.telegram.org",
                "-keyout", str(temp / "key"), "-out", str(temp / "cert"))
        os.chmod(temp / "key", 0o600)
        os.chmod(temp / "cert", 0o644)
        os.link(temp / "key", key)
        os.link(temp / "cert", cert)


def create_key(base):
    path = base / "signing-key"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except FileExistsError:
        trusted(path, 0o600)
        if path.stat().st_size != 32:
            raise ValueError("invalid signing key")
        return
    try:
        if os.write(fd, os.urandom(32)) != 32:
            raise RuntimeError("could not create signing key")
        os.fsync(fd)
    finally:
        os.close(fd)


def issue_leaf(base, private, gid):
    bundle = base / "server.pem"
    if bundle.exists() or bundle.is_symlink():
        trusted(bundle, 0o640, gid)
        verify = command("openssl", "verify", "-CAfile", str(base / "ca.crt"),
                         "-verify_hostname", "api.telegram.org", str(bundle), check=False)
        expiration = command("openssl", "x509", "-in", str(bundle), "-checkend", str(RENEW_BEFORE),
                             "-noout", check=False)
        public = command("openssl", "x509", "-in", str(bundle), "-pubkey", "-noout", check=False)
        private_key = command("openssl", "pkey", "-in", str(bundle), "-pubout", check=False)
        if (verify.returncode == expiration.returncode == public.returncode == private_key.returncode == 0
                and public.stdout == private_key.stdout):
            return False
    with tempfile.TemporaryDirectory(dir=private, prefix=".leaf-") as name:
        temp = Path(name)
        extensions = temp / "extensions"
        extensions.write_text("subjectAltName=DNS:api.telegram.org\n"
                              "basicConstraints=critical,CA:FALSE\n"
                              "keyUsage=critical,digitalSignature\n"
                              "extendedKeyUsage=serverAuth\n")
        command("openssl", "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-nodes", "-subj", "/CN=api.telegram.org", "-keyout", str(temp / "key"),
                "-out", str(temp / "request"))
        command("openssl", "x509", "-req", "-in", str(temp / "request"), "-CA", str(base / "ca.crt"),
                "-CAkey", str(private / "ca.key"), "-set_serial", str(int.from_bytes(os.urandom(16), "big")),
                "-days", "365", "-extfile", str(extensions), "-out", str(temp / "cert"))
        data = (temp / "cert").read_bytes() + (temp / "key").read_bytes()
        target = base / (".server-" + os.urandom(8).hex())
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            os.fchown(fd, 0, gid)
            os.fchmod(fd, 0o640)
            if os.write(fd, data) != len(data):
                raise RuntimeError("could not write certificate")
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(target, bundle)
    return True


def provision(base, gid):
    directory(base, 0o750, gid)
    private = base / "private"
    directory(private, 0o700)
    lock = private / "provision.lock"
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        trusted(lock, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        create_ca(base, private)
        create_key(base)
        changed = issue_leaf(base, private, gid)
        directory_fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        return changed
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", default="/etc/t4panel-telegram-proxy")
    parser.add_argument("--group", default="caddy")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("certificate provisioning requires root")
    base = Path(args.directory)
    if not base.is_absolute() or ".." in base.parts:
        parser.error("certificate directory must be absolute")
    print("renewed" if provision(base, grp.getgrnam(args.group).gr_gid) else "unchanged")


if __name__ == "__main__":
    main()
