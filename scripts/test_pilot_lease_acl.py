#!/usr/bin/env python3
"""Rehearse a synthetic directory ACL gate and recovery after process death."""
import base64
import json
import os
from pathlib import Path
import select
import stat
import subprocess
import sys

ACL = 'system.posix_acl_access'


def command(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=5)


def recover(fd, path, original, gated):
    info, current = os.fstat(fd), path.lstat()
    if ((info.st_dev, info.st_ino) != (current.st_dev, current.st_ino)
            or (info.st_dev, info.st_ino, info.st_gid) != (original['device'], original['inode'], original['gid'])
            or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != gated['mode']
            or os.getxattr(fd, ACL) != base64.b64decode(gated['acl'])):
        raise ValueError('synthetic gate changed')
    os.setxattr(fd, ACL, base64.b64decode(original['acl']))
    os.fchmod(fd, original['mode'])
    os.fsync(fd)
    if stat.S_IMODE(os.fstat(fd).st_mode) != original['mode'] or os.getxattr(fd, ACL) != base64.b64decode(original['acl']):
        raise ValueError('synthetic ACL did not restore')


def writer(path):
    code = '''import errno,os,sys
d=os.open(sys.argv[1],os.O_RDONLY|os.O_DIRECTORY)
print('ready',flush=True)
sys.stdin.readline()
try:
    f=os.open('probe',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600,dir_fd=d)
    os.close(f)
    print('allowed',flush=True)
except OSError as e:
    print('denied' if e.errno in (errno.EACCES,errno.EPERM) else 'error',flush=True)
os.close(d)
'''
    child = subprocess.Popen(['/usr/sbin/runuser', '-u', 'nobody', '--', sys.executable, '-c', code, str(path)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if not select.select([child.stdout], [], [], 5)[0] or child.stdout.readline().strip() != 'ready':
        child.kill()
        child.wait(timeout=5)
        raise RuntimeError('synthetic directory writer did not start')
    return child


def journal_and_gate(fd, path, root, original, gated):
    child = os.fork()
    if child == 0:
        try:
            record = json.dumps({'original': original, 'gated': gated}, separators=(',', ':')).encode()
            descriptor = os.open(root / 'acl-journal.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
            os.write(descriptor, record)
            os.fsync(descriptor)
            os.close(descriptor)
            parent = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            os.fsync(parent)
            os.close(parent)
            os.fchmod(fd, gated['mode'])
            os.fsync(fd)
            os._exit(73)
        except BaseException:
            os._exit(74)
    _, status = os.waitpid(child, 0)
    if os.waitstatus_to_exitcode(status) != 73:
        raise RuntimeError('synthetic directory gate failed')
    assert stat.S_IMODE((root / 'acl-journal.json').stat().st_mode) == 0o600
    saved = json.loads((root / 'acl-journal.json').read_bytes())
    assert saved == {'original': original, 'gated': gated}
    assert (os.fstat(fd).st_dev, os.fstat(fd).st_ino) == (path.stat().st_dev, path.stat().st_ino)
    return saved


def exercise(root):
    path, scratch = root / 'acl-tree', root / 'acl-scratch'
    path.mkdir(mode=0o770)
    scratch.mkdir(mode=0o700)
    command('setfacl', '-m', 'u:nobody:rwx', str(path))
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    temp = os.open(scratch, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    child = None
    try:
        info = os.fstat(fd)
        original = {'device': info.st_dev, 'inode': info.st_ino, 'gid': info.st_gid,
                    'mode': stat.S_IMODE(info.st_mode),
                    'acl': base64.b64encode(os.getxattr(fd, ACL)).decode()}
        os.fchmod(temp, original['mode'])
        os.setxattr(temp, ACL, base64.b64decode(original['acl']))
        os.fchmod(temp, original['mode'] & ~0o022)
        gated = {'mode': stat.S_IMODE(os.fstat(temp).st_mode),
                 'acl': base64.b64encode(os.getxattr(temp, ACL)).decode()}
        child = writer(path)
        saved = journal_and_gate(fd, path, root, original, gated)
        child.stdin.write('\n')
        child.stdin.flush()
        output, error = child.communicate(timeout=5)
        assert child.returncode == 0 and output.strip() == 'denied' and not error
        child = None
        command('setfacl', '-m', 'u:www-data:r-x', str(path))
        try:
            recover(fd, path, saved['original'], saved['gated'])
            raise AssertionError('changed synthetic ACL was accepted')
        except ValueError:
            pass
        os.setxattr(fd, ACL, base64.b64decode(gated['acl']))
        os.fchmod(fd, gated['mode'])
        recover(fd, path, saved['original'], saved['gated'])
        child = writer(path)
        child.stdin.write('\n')
        child.stdin.flush()
        output, error = child.communicate(timeout=5)
        assert child.returncode == 0 and output.strip() == 'allowed' and not error
        child = None
    finally:
        if child is not None:
            child.kill()
            child.wait(timeout=5)
        os.close(temp)
        os.close(fd)
