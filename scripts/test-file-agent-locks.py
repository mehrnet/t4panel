#!/usr/bin/env python3
"""Exercise cooperating file writers using independent disposable agents."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import threading

import test_pilot_php_editor as editor

SPEC = importlib.util.spec_from_file_location('tracked', Path(__file__).with_name('test-tracked-write-http.py'))
tracked = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tracked)


def prepare(root):
    trees = root / 'trees'
    trees.mkdir(mode=0o755)
    for bot in (tracked.FIRST, tracked.PEER):
        tree = trees / bot
        tree.mkdir(mode=0o755)
        config = tree / 'config.php'
        config.write_text('before')
        editor.permit(tree, config)
    tracked.worktrees.ownership.make_stage(trees, 'nobody')
    return trees


class Agent:
    def __init__(self, binary, root, trees, name, dynamic):
        snapshot = root / name
        snapshot.mkdir(mode=0o755)
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        env = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin',
               'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}', 'T4PANEL_AGENT_TOKEN': tracked.TOKEN,
               'T4PANEL_AGENT_ZONE': tracked.ZONE, 'T4PANEL_AGENT_GRANT_KEY': tracked.KEY.hex(),
               'T4PANEL_AGENT_FILE_ROOT': str(snapshot), 'T4PANEL_AGENT_WORKTREE_PARENT': str(trees)}
        if dynamic:
            env['T4PANEL_AGENT_DYNAMIC_WORKTREES'] = '1'
        else:
            env['T4PANEL_AGENT_WORKTREES'] = json.dumps({bot: str(trees / bot)
                                                       for bot in (tracked.FIRST, tracked.PEER)})
        self.log = tempfile.TemporaryFile()
        self.process = subprocess.Popen([str(binary), 'serve'], env=env, preexec_fn=tracked.drop_privileges,
                                        stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True)
        self.base = f'http://127.0.0.1:{port}'
        try:
            tracked.worktrees.wait_ready(self.process, self.base, tracked.TOKEN, self.log)
        except BaseException:
            self.close()
            raise

    def request(self, method, bot, path='', body=None, grant=None):
        return tracked.worktrees.call(self.base, method, f'/v1/files/{bot}{path}',
                                      grant or tracked.grant(bot), body)

    def save(self, bot, expected, text):
        return self.request('PUT', bot, '/config.php', {'expected': expected, 'text': text})

    def close(self):
        tracked.worktrees.stop_server(self.process, self.log)


def locked_requests(agents, trees):
    fd = os.open(trees / tracked.FIRST, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for agent in agents:
            status, body = agent.save(tracked.FIRST, 'before', 'blocked')
            tracked.worktrees.expect(status, 423, body)
            status, body = agent.request('POST', tracked.FIRST, body={'action': 'mkdir', 'path': 'blocked'})
            tracked.worktrees.expect(status, 423, body)
            status, body = agent.request('GET', tracked.FIRST, '/config.php')
            tracked.worktrees.expect(status, 200, body)
            assert json.loads(body)['text'] == 'before'
        status, body = agents[0].save(tracked.PEER, 'before', 'peer')
        tracked.worktrees.expect(status, 200, body)
        assert not (trees / tracked.FIRST / 'blocked').exists()
    finally:
        os.close(fd)


def racing_saves(agents, tree):
    current = 'before'
    with ThreadPoolExecutor(max_workers=2) as pool:
        for index in range(20):
            barrier = threading.Barrier(2)
            candidates = [f'{index}-{side}-' + 'x' * 262144 for side in ('a', 'b')]
            def save(pair):
                agent, value = pair
                barrier.wait(timeout=5)
                return agent.save(tracked.FIRST, current, value)[0]
            results = list(pool.map(save, zip(agents, candidates)))
            assert sorted(results) in ([200, 409], [200, 423]), results
            current = candidates[results.index(200)]
            assert (tree / 'config.php').read_text() == current


def crashed_holder_releases(agent, tree):
    code = ('import fcntl,os,sys,time; '
            'fd=os.open(sys.argv[1], os.O_RDONLY|os.O_DIRECTORY); '
            'fcntl.flock(fd, fcntl.LOCK_EX); print("locked", flush=True); time.sleep(60)')
    holder = subprocess.Popen([sys.executable, '-c', code, str(tree)], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, preexec_fn=tracked.drop_privileges)
    try:
        assert select.select([holder.stdout], [], [], 5)[0]
        assert holder.stdout.readline() == b'locked\n'
        status, body = agent.save(tracked.FIRST, 'before', 'blocked')
        tracked.worktrees.expect(status, 423, body)
    finally:
        holder.kill()
        holder.wait(timeout=5)
        holder.stdout.close()
    status, body = agent.save(tracked.FIRST, 'before', 'before')
    tracked.worktrees.expect(status, 200, body)


def exercise(binary, root):
    trees = prepare(root)
    first = Agent(binary, root, trees, 'static-snapshot', dynamic=False)
    try:
        second = Agent(binary, root, trees, 'dynamic-snapshot', dynamic=True)
        try:
            path = f'/v1/php/{tracked.FIRST}/runtime'
            status, body = tracked.worktrees.call(first.base, 'GET', path, tracked.grant(tracked.FIRST))
            tracked.worktrees.expect(status, 200, body)
            assert json.loads(body)['botId'] == tracked.FIRST
            status, body = tracked.worktrees.call(first.base, 'GET', path, tracked.grant(tracked.PEER))
            tracked.worktrees.expect(status, 401, body)
            locked_requests((first, second), trees)
            crashed_holder_releases(first, trees / tracked.FIRST)
            racing_saves((first, second), trees / tracked.FIRST)
            status, body = second.request('PUT', tracked.PEER, '/config.php',
                                          {'expected': 'peer', 'text': 'wrong'}, tracked.grant(tracked.FIRST))
            tracked.worktrees.expect(status, 401, body)
            assert (trees / tracked.PEER / 'config.php').read_text() == 'peer'
        finally:
            second.close()
    finally:
        first.close()


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true' or len(sys.argv) != 2:
        raise SystemExit('requires a disposable root CI runner and agent binary')
    root = Path('/var/lib') / f't4panel-file-lock-ci-{os.getpid()}'
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    try:
        binary = root / 't4panel-agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        exercise(binary, root)
    finally:
        shutil.rmtree(root)
    print('independent agents serialize same-bot mutations while reads and peer writes remain available')


if __name__ == '__main__':
    main()
