#!/usr/bin/env python3
"""Exercise synthetic PHP config edits through an unprivileged agent."""
from concurrent.futures import ThreadPoolExecutor
import copy
import os
from pathlib import Path
import pwd
import socket
import subprocess
import tempfile

import t4panel_pilot_php_render as RENDER
import test_worktree_owner_guard as ownership

BOT = '8863203143'


def permit(tree, config):
    subprocess.run(['setfacl', '-m', 'u:nobody:rwx,u:www-data:rwx', str(tree)], check=True)
    account = pwd.getpwnam('nobody')
    os.chown(config, account.pw_uid, account.pw_gid)
    config.chmod(0o660)
    subprocess.run(['setfacl', '-m', 'u:www-data:rw', str(config)], check=True)


def metadata(path):
    info = path.stat()
    return info.st_uid, info.st_gid, info.st_mode & 0o777, os.getxattr(path, 'system.posix_acl_access')


def reject_invalid_renderer(content, inspection, entry):
    overlap = copy.deepcopy(inspection)
    overlap['fields']['$passworddb'] = dict(overlap['fields']['$usernamedb'])
    for data, tokens, credential in ((content + b' ', inspection, entry),
                                      (content, overlap, entry),
                                      (content, inspection, {**entry, 'purpose': 'panel'})):
        try:
            RENDER.render(data, tokens, credential)
            raise AssertionError('unsafe credential rendering accepted')
        except ValueError:
            pass


class Editor:
    def __init__(self, binary, root, trees, tracked, user='nobody', create_stage=True):
        self.tracked = tracked
        self.worktrees = tracked.worktrees
        self.grant = tracked.grant(BOT)
        self.path = f'/v1/files/{BOT}/config.php'
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        snapshot = root / 'snapshot'
        snapshot.mkdir(mode=0o755)
        if create_stage:
            ownership.make_stage(trees, user)
        env = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin',
               'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}', 'T4PANEL_AGENT_TOKEN': tracked.TOKEN,
               'T4PANEL_AGENT_ZONE': tracked.ZONE, 'T4PANEL_AGENT_GRANT_KEY': tracked.KEY.hex(),
               'T4PANEL_AGENT_FILE_ROOT': str(snapshot), 'T4PANEL_AGENT_WORKTREE_PARENT': str(trees),
               'T4PANEL_AGENT_PILOT_WORKTREE': str(trees / BOT)}
        self.log = tempfile.TemporaryFile()
        command = [str(binary), 'serve']
        if user is not None:
            command = ['/usr/sbin/runuser', '-u', user, '--', *command]
        self.process = subprocess.Popen(command,
                                        env=env, stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True)
        self.base = f'http://127.0.0.1:{port}'
        try:
            self.worktrees.wait_ready(self.process, self.base, tracked.TOKEN, self.log)
        except BaseException:
            self.close()
            raise

    def save(self, expected, replacement):
        code, _body = self.worktrees.call(self.base, 'PUT', self.path, self.grant,
                                           {'expected': expected.decode(), 'text': replacement.decode()})
        return code

    def concurrent_edits(self, original, path):
        edits = (original + b'\n// synthetic edit A\n', original + b'\n// synthetic edit B\n')
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda value: self.save(original, value), edits))
        assert sorted(results) == [200, 409]
        winner = path.read_bytes()
        assert winner in edits and self.save(original, b'stale') == 409
        assert self.save(winner, original) == 200

    def close(self):
        self.worktrees.stop_server(self.process, self.log)
