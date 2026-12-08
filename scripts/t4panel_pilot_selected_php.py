#!/usr/bin/env python3
"""Pin the PHP CLI corresponding to the static test-pilot FPM process."""
import os
from pathlib import Path
import re
import stat
import subprocess

from t4panel_pilot_fpm_identity import stamp


def trusted_file(path, executable=True):
    path = Path(path)
    if not path.is_absolute() or os.path.realpath(path) != str(path):
        raise ValueError('unsafe selected PHP path')
    for ancestor in path.parents:
        info = ancestor.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('unsafe selected PHP directory')
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
            or info.st_mode & 0o022 or (executable and not info.st_mode & 0o111)
            or not 0 < info.st_size <= 128 * 1024 * 1024):
        raise ValueError('unsafe selected PHP executable')
    return stamp(info)


def cli_path(fpm):
    bundled = re.fullmatch(r'/opt/t4panel/php/(7\.4|8\.[0-6])/usr/sbin/php-fpm\1', fpm)
    system = re.fullmatch(r'/usr/sbin/php-fpm(7\.4|8\.[0-6])', fpm)
    if bundled:
        minor = bundled.group(1)
        return Path(f'/opt/t4panel/php/{minor}/usr/bin/php{minor}'), minor
    if system:
        minor = system.group(1)
        return Path(f'/usr/bin/php{minor}'), minor
    raise ValueError('unsupported test-pilot FPM executable')


def version(command):
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5,
                            check=True, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}, cwd='/')
    if len(result.stdout) > 4096:
        raise ValueError('invalid PHP version output')
    return result.stdout.decode('ascii')


def tokenizer_path(cli, fpm, minor):
    code = 'echo function_exists("token_get_all") ? "1" : "0";'
    available = version([str(cli), '-n', '-r', code]).strip()
    if available == '1':
        return None, None
    if available != '0':
        raise ValueError('invalid tokenizer probe')
    directory = version([str(cli), '-n', '-r', 'echo ini_get("extension_dir");']).strip()
    if not re.fullmatch(r'/usr/lib/php/[0-9]{8}(?:-zts)?', directory):
        raise ValueError('unsupported PHP extension directory')
    prefix = f'/opt/t4panel/php/{minor}' if fpm.startswith('/opt/t4panel/php/') else ''
    path = Path(prefix + directory) / 'tokenizer.so'
    info = trusted_file(path, executable=False)
    enabled = version([str(cli), '-n', '-d', 'extension=' + str(path), '-r', code]).strip()
    if enabled != '1' or trusted_file(path, executable=False) != info:
        raise ValueError('selected PHP tokenizer is unavailable')
    return str(path), info


def same_mount(pid, path):
    host = os.stat(path)
    process = os.stat(f'/proc/{pid}/root' + str(path))
    return (host.st_dev, host.st_ino) == (process.st_dev, process.st_ino)


class SelectedPHP:
    def __init__(self, identity):
        self.identity = identity
        identity.verify()
        self.fpm = os.readlink(f'/proc/{identity.pid}/exe')
        self.path, minor = cli_path(self.fpm)
        self.info = trusted_file(self.path)
        self.version = version([str(self.path), '-n', '-r', 'echo PHP_VERSION;']).strip()
        fpm_version = version([self.fpm, '-n', '-v'])
        if (not re.fullmatch(re.escape(minor) + r'\.[0-9]+(?:[-+._A-Za-z0-9]*)?', self.version)
                or not fpm_version.startswith('PHP ' + self.version + ' ')):
            raise ValueError('PHP CLI and FPM versions differ')
        self.tokenizer, self.tokenizer_info = tokenizer_path(self.path, self.fpm, minor)
        self.verify()

    def verify(self):
        self.identity.verify()
        if (os.readlink(f'/proc/{self.identity.pid}/exe') != self.fpm
                or trusted_file(self.fpm) != self.identity.binary or trusted_file(self.path) != self.info
                or not same_mount(self.identity.pid, self.path)):
            raise RuntimeError('selected PHP runtime changed')
        if self.tokenizer and (trusted_file(self.tokenizer, executable=False) != self.tokenizer_info
                               or not same_mount(self.identity.pid, self.tokenizer)):
            raise RuntimeError('selected PHP tokenizer changed')
