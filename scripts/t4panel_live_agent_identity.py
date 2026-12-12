#!/usr/bin/env python3
"""Pin a running agent and its journal lock for a test-bot capture."""
import fcntl
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess

UNITS = {'t4panel-agent.service', 't8panel-agent.service'}
HEX = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)
INVOCATION = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)


def unit_state(unit):
    if unit not in UNITS:
        raise ValueError('unsupported agent unit')
    result = subprocess.run(['/usr/bin/systemctl', 'show', unit, '--property=ActiveState',
                             '--property=MainPID', '--property=InvocationID'], stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=5, check=True,
                            env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LANG': 'C.UTF-8'})
    fields = {}
    for line in result.stdout.splitlines():
        if '=' not in line:
            raise RuntimeError('invalid agent unit report')
        key, value = line.split('=', 1)
        if key in fields:
            raise RuntimeError('invalid agent unit report')
        fields[key] = value
    if (set(fields) != {'ActiveState', 'MainPID', 'InvocationID'} or fields['ActiveState'] != 'active'
            or not fields['MainPID'].isdigit() or int(fields['MainPID']) < 2
            or not INVOCATION.fullmatch(fields['InvocationID'])):
        raise RuntimeError('agent unit cannot be verified')
    return int(fields['MainPID']), fields['InvocationID']


def process_start(pid):
    content = Path(f'/proc/{pid}/stat').read_bytes()
    tail = content.rsplit(b')', 1)
    if len(tail) != 2 or len(tail[1].split()) < 20:
        raise RuntimeError('agent process cannot be verified')
    return int(tail[1].split()[19])


def process_environment(pid, journal, fences, required_roots=None, required_zone=None, required_registry=None,
                        required_socket=None, required_worktree=None):
    with open(f'/proc/{pid}/environ', 'rb') as source:
        raw = source.read(256 * 1024 + 1)
    if len(raw) > 256 * 1024:
        raise RuntimeError('agent environment exceeds limit')
    needed = {b'T4PANEL_AGENT_WRITE_JOURNAL': os.fsencode(journal),
              b'T4PANEL_AGENT_MUTATION_FENCE_ROOT': os.fsencode(fences),
              b'T4PANEL_AGENT_MUTATION_FENCE_SEALS': b'1'}
    roots = required_roots or {}
    allowed = {'T4PANEL_AGENT_ACCESS_GATE_ROOT', 'T4PANEL_AGENT_ACCESS_EPOCH_ROOT',
               'T4PANEL_AGENT_REVOCATION_ROOT'}
    if not set(roots).issubset(allowed):
        raise ValueError('unsupported agent root requirement')
    for key, path in roots.items():
        path = Path(path)
        if not path.is_absolute() or os.path.realpath(path) != str(path):
            raise ValueError('unsafe required agent root')
        needed[key.encode('ascii')] = os.fsencode(path)
    if 'T4PANEL_AGENT_REVOCATION_ROOT' in roots:
        if not isinstance(required_zone, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,62}', required_zone):
            raise ValueError('session transfer requires a source zone identity')
        needed[b'T4PANEL_AGENT_ZONE'] = required_zone.encode('ascii')
    if required_registry is not None:
        registry = Path(required_registry)
        if not registry.is_absolute() or os.path.realpath(registry.parent) != str(registry.parent):
            raise ValueError('unsafe required database registry')
        needed[b'T4PANEL_AGENT_DATABASE_REGISTRY'] = os.fsencode(registry)
    if required_socket is not None and (required_registry is None or not Path(required_socket).is_absolute()
            or os.path.realpath(required_socket) != str(required_socket)):
        raise ValueError('unsafe required database socket')
    worktree_paths = ()
    if required_worktree is not None:
        parent, bot = required_worktree
        parent = Path(parent)
        if (not parent.is_absolute() or os.path.realpath(parent) != str(parent)
                or not isinstance(bot, str) or not re.fullmatch(r'[1-9][0-9]{0,19}', bot)):
            raise ValueError('unsafe required worktree')
        needed[b'T4PANEL_AGENT_WORKTREE_PARENT'] = os.fsencode(parent)
        needed[b'T4PANEL_AGENT_DYNAMIC_WORKTREES'] = b'1'
        worktree_paths = (parent, parent / bot)
    found = {}
    has_file_root = False
    for item in raw.split(b'\x00'):
        if b'=' not in item:
            continue
        key, value = item.split(b'=', 1)
        if key == b'T4PANEL_AGENT_REVOCATION_ROOT' and key not in needed:
            raise RuntimeError('session revocation state is not included in this recovery capture')
        if required_registry is not None and key in (b'T4PANEL_AGENT_DATABASES', b'T4PANEL_AGENT_DATABASE_EDIT_BOT',
                                                     b'T4PANEL_AGENT_DATABASE_EDIT_BOTS'):
            raise RuntimeError('agent has an ambiguous database configuration')
        if required_worktree is not None and key in (b'T4PANEL_AGENT_WORKTREES', b'T4PANEL_AGENT_PILOT_WORKTREE'):
            raise RuntimeError('agent has an ambiguous worktree configuration')
        if required_worktree is not None and key == b'T4PANEL_AGENT_FILE_ROOT':
            if has_file_root or not value:
                raise RuntimeError('invalid agent file root')
            has_file_root = True
        if key in needed:
            if key in found:
                raise RuntimeError('duplicate agent configuration')
            found[key] = value
    if found != needed:
        raise RuntimeError('agent is not configured for sealed journal capture')
    if required_worktree is not None and not has_file_root:
        raise RuntimeError('agent has no file workspace configured')
    command = Path(f'/proc/{pid}/cmdline').read_bytes().rstrip(b'\x00').split(b'\x00')
    if len(command) != 2 or command[1] != b'serve':
        raise RuntimeError('agent is not running its server')
    registry_parent = () if required_registry is None else (Path(required_registry).parent,)
    database_socket = () if required_socket is None else (Path(required_socket),)
    for path in (journal, fences, *roots.values(), *registry_parent, *database_socket, *worktree_paths):
        host, process = os.stat(path), os.stat(f'/proc/{pid}/root' + os.fspath(path))
        if (host.st_dev, host.st_ino) != (process.st_dev, process.st_ino):
            raise RuntimeError('agent directory differs from the host')
    if 'T4PANEL_AGENT_REVOCATION_ROOT' in roots:
        from t4panel_session_transfer_capability import verify
        verify(pid)


def executable(pid, expected):
    if not isinstance(expected, str) or not HEX.fullmatch(expected):
        raise ValueError('invalid expected agent digest')
    path = f'/proc/{pid}/exe'
    with open(path, 'rb') as binary:
        before = os.fstat(binary.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != 0 or before.st_nlink != 1
                or before.st_mode & 0o022 or not 0 < before.st_size <= 128 * 1024 * 1024):
            raise RuntimeError('unsafe running agent executable')
        digest = hashlib.sha256()
        while chunk := binary.read(1024 * 1024):
            digest.update(chunk)
        after = os.fstat(binary.fileno())
    stamp = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
    if digest.hexdigest() != expected or stamp(before) != stamp(after) or stamp(before) != stamp(os.stat(path)):
        raise RuntimeError('running agent executable does not match the expected digest')
    return stamp(before)


def lock_holder(pid, lock):
    info = os.fstat(lock)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        pass
    else:
        fcntl.flock(lock, fcntl.LOCK_UN)
        raise RuntimeError('agent journal lock is not held')
    held = False
    with open('/proc/locks', encoding='ascii') as source:
        for line in source:
            fields = line.split()
            if len(fields) < 8 or fields[1:4] != ['FLOCK', 'ADVISORY', 'WRITE'] or fields[4] != str(pid):
                continue
            parts = fields[5].split(':')
            if len(parts) == 3 and (int(parts[0], 16), int(parts[1], 16), int(parts[2])) == (
                    os.major(info.st_dev), os.minor(info.st_dev), info.st_ino):
                held = True
                break
    if not held:
        raise RuntimeError('expected agent does not hold the journal lock')


class AgentIdentity:
    def __init__(self, unit, expected, journal, fences, owner, required_roots=None, required_zone=None,
                 required_registry=None, required_socket=None, required_worktree=None):
        if os.geteuid() != 0 or type(owner) is not int or owner <= 0:
            raise PermissionError('agent observation requires root and an unprivileged agent')
        self.unit, self.journal, self.fences, self.owner = unit, Path(journal), Path(fences), owner
        self.required_roots = dict(required_roots or {})
        self.required_zone = required_zone
        self.required_registry = required_registry
        self.required_socket = required_socket
        self.required_worktree = required_worktree
        self.pid, self.invocation = unit_state(unit)
        self.started = process_start(self.pid)
        self.executable = executable(self.pid, expected)

    def verify(self, lock):
        if unit_state(self.unit) != (self.pid, self.invocation) or process_start(self.pid) != self.started:
            raise RuntimeError('running agent changed')
        if os.stat(f'/proc/{self.pid}').st_uid != self.owner:
            raise RuntimeError('agent identity does not own the journal')
        info = os.stat(f'/proc/{self.pid}/exe')
        stamp = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if stamp != self.executable:
            raise RuntimeError('running agent executable changed')
        process_environment(self.pid, self.journal, self.fences, self.required_roots, self.required_zone,
                            self.required_registry, self.required_socket, self.required_worktree)
        lock_holder(self.pid, lock)
        if unit_state(self.unit) != (self.pid, self.invocation) or process_start(self.pid) != self.started:
            raise RuntimeError('running agent changed')
