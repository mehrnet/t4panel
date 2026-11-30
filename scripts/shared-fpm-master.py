#!/usr/bin/env python3
"""Run one shared PHP-FPM master for a supported PHP version."""
import argparse
import os
from pathlib import Path
import stat
import subprocess
import sys


CONFIG_ROOT = Path("/etc/t4panel/php-fpm")
VERSIONS = {"7.4", "8.1", "8.2", "8.3", "8.4", "8.5", "8.6"}


def binary(version):
    if version not in VERSIONS:
        raise ValueError("unsupported PHP version")
    if version == "8.2":
        return Path("/usr/sbin/php-fpm8.2")
    return Path(f"/opt/t4panel/php/{version}/usr/sbin/php-fpm{version}")


def checked_config(version, root):
    binary(version)
    root = os.fspath(root)
    config_root = Path(root)
    if not config_root.is_absolute() or any(part in (".", "..") for part in root.split("/")):
        raise ValueError("PHP-FPM config root must be an absolute normalized path")
    config = config_root / version / "fpm.conf"
    try:
        metadata = config.lstat()
    except FileNotFoundError as error:
        raise ValueError("shared PHP-FPM master config is missing") from error
    if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0
            or metadata.st_nlink != 1 or metadata.st_mode & 0o022):
        raise ValueError("shared PHP-FPM master config is missing or unsafe")
    return config


def validate(version, root=CONFIG_ROOT, binary_override=None):
    config = checked_config(version, root)
    executable = Path(binary_override) if binary_override else binary(version)
    if not executable.is_absolute():
        raise ValueError("PHP-FPM binary must be an absolute path")
    result = subprocess.run([str(executable), "-t", "-y", str(config)],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or "FPM config rejected").strip())


def serve(version, root=CONFIG_ROOT, binary_override=None):
    if os.geteuid() != 0:
        raise PermissionError("shared PHP-FPM masters must run under the root service manager")
    validate(version, root, binary_override)
    executable = Path(binary_override) if binary_override else binary(version)
    config = checked_config(version, root)
    os.execv(executable, [str(executable), "--nodaemonize", "--fpm-config", str(config)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("validate", "serve"))
    parser.add_argument("php_version")
    parser.add_argument("--config-root", default=str(CONFIG_ROOT))
    parser.add_argument("--binary")
    args = parser.parse_args()
    try:
        if args.action == "validate":
            validate(args.php_version, args.config_root, args.binary)
        else:
            serve(args.php_version, args.config_root, args.binary)
    except Exception as error:
        print(f"t4panel shared PHP-FPM master: {error}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
