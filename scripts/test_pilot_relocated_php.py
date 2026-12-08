#!/usr/bin/env python3
"""Relocate a disposable CI PHP runtime and hide its system tokenizer."""
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess

PREFIX = Path('/opt/t4panel')
ORIGINAL = None
BACKUP = None
CREATED = False


def output(*args):
    return subprocess.check_output(args, timeout=10, text=True, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}).strip()


def prepare(fpm):
    global ORIGINAL, BACKUP, CREATED
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true' or os.path.lexists(PREFIX):
        raise RuntimeError('requires an empty disposable PHP prefix')
    match = re.fullmatch(r'/usr/sbin/php-fpm(7\.4|8\.[0-6])', str(fpm))
    if not match:
        raise RuntimeError('unsupported fixture PHP version')
    minor = match.group(1)
    cli = Path(f'/usr/bin/php{minor}')
    if output(str(cli), '-n', '-r', 'echo function_exists("token_get_all") ? "1" : "0";') != '0':
        raise RuntimeError('fixture requires a dynamic tokenizer')
    directory = output(str(cli), '-n', '-r', 'echo ini_get("extension_dir");')
    if not re.fullmatch(r'/usr/lib/php/[0-9]{8}(?:-zts)?', directory):
        raise RuntimeError('unsupported fixture extension directory')
    source = Path(directory) / 'tokenizer.so'
    info = source.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1:
        raise RuntimeError('unsafe fixture tokenizer')
    target_root = PREFIX / 'php' / minor
    try:
        opt = PREFIX.parent.lstat()
        print(f'disposable /opt: uid={opt.st_uid} mode={stat.S_IMODE(opt.st_mode):04o}', flush=True)
        PREFIX.mkdir(mode=0o755)
        CREATED = True
        for origin, target in ((Path(fpm), target_root / 'usr/sbin' / Path(fpm).name),
                               (cli, target_root / 'usr/bin' / cli.name),
                               (source, target_root / directory.lstrip('/') / 'tokenizer.so')):
            target.parent.mkdir(parents=True, exist_ok=True)
            for parent in (target.parent, *target.parent.parents):
                if parent == PREFIX.parent:
                    break
                parent.chmod(0o755)
            shutil.copyfile(origin, target)
            target.chmod(0o755 if origin != source else 0o644)
        backup = source.with_name('.t4panel-tokenizer-' + secrets.token_hex(12))
        if os.path.lexists(backup):
            raise RuntimeError('fixture backup already exists')
        os.rename(source, backup)
        ORIGINAL, BACKUP = source, backup
        return target_root / 'usr/sbin' / Path(fpm).name
    except BaseException:
        restore()
        raise


def restore():
    global ORIGINAL, BACKUP, CREATED
    if BACKUP is not None:
        if os.path.lexists(ORIGINAL) or not BACKUP.is_file():
            raise RuntimeError('fixture tokenizer could not be restored safely')
        os.rename(BACKUP, ORIGINAL)
        ORIGINAL = BACKUP = None
    if CREATED:
        shutil.rmtree(PREFIX)
        CREATED = False
