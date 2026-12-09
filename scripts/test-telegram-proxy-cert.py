#!/usr/bin/env python3
"""Rehearse the local CA and reject certificates for other domains."""
import importlib.util
import os
from pathlib import Path
import stat
import subprocess
import tempfile

SOURCE = Path(__file__).with_name("provision-telegram-proxy-cert.py")
SPEC = importlib.util.spec_from_file_location("provision_telegram_proxy_cert", SOURCE)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def command(*args):
    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)


def run():
    if os.geteuid() != 0:
        raise RuntimeError("certificate fixture requires root")
    with tempfile.TemporaryDirectory() as name:
        root = Path(name) / "proxy"
        assert MODULE.provision(root, 0) is True
        key = (root / "signing-key").read_bytes()
        bundle = (root / "server.pem").read_bytes()
        assert len(key) == 32
        for path, mode in ((root / "ca.crt", 0o644), (root / "private" / "ca.key", 0o600),
                           (root / "server.pem", 0o640), (root / "signing-key", 0o600)):
            assert stat.S_IMODE(path.stat().st_mode) == mode
        assert MODULE.provision(root, 0) is False
        assert (root / "signing-key").read_bytes() == key
        assert (root / "server.pem").read_bytes() == bundle
        assert command("openssl", "verify", "-CAfile", str(root / "ca.crt"), "-verify_hostname",
                       "api.telegram.org", str(root / "server.pem")).returncode == 0
        extensions = Path(name) / "evil.ext"
        extensions.write_text("subjectAltName=DNS:example.org\nextendedKeyUsage=serverAuth\n")
        assert command("openssl", "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                       "-nodes", "-subj", "/CN=example.org", "-keyout", name + "/evil.key",
                       "-out", name + "/evil.csr").returncode == 0
        assert command("openssl", "x509", "-req", "-in", name + "/evil.csr", "-CA", str(root / "ca.crt"),
                       "-CAkey", str(root / "private" / "ca.key"), "-set_serial", "99", "-days", "1",
                       "-extfile", str(extensions), "-out", name + "/evil.crt").returncode == 0
        assert command("openssl", "verify", "-CAfile", str(root / "ca.crt"), name + "/evil.crt").returncode != 0
        # A certificate with a mismatched key must be renewed, not silently reused.
        certificate = bundle.split(b"-----BEGIN PRIVATE KEY-----")[0]
        (root / "server.pem").write_bytes(certificate + (Path(name) / "evil.key").read_bytes())
        assert MODULE.provision(root, 0) is True
        assert (root / "signing-key").read_bytes() == key
    print("Telegram proxy CA and renewal checks passed")


if __name__ == "__main__":
    run()
