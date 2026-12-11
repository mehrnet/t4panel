#!/usr/bin/env python3
"""Exercise the shipped socket service on an isolated systemd CI runner."""
import json
import hashlib
import hmac
from http.client import HTTPConnection
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import socket
import sys
import time

SOURCE = Path(__file__).resolve().parents[1]
BOT = '8863203143'
THIRD, UNCONFIGURED = '7654321098', '7654321099'
LIB = Path('/usr/local/libexec/t4panel')
ROOT = Path('/t4panel')
CONFIG = Path('/etc/t4panel')
UNIT = Path('/etc/systemd/system')
RUN = Path('/run/t4panel-lifecycle')


def command(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True).stdout.strip()


def ensure_clean():
    for path in (LIB, ROOT, CONFIG, RUN, UNIT / 't4panel-agent.service',
                 UNIT / 't4panel-git-history.socket', UNIT / 't4panel-git-history@.service'):
        if os.path.lexists(path):
            raise RuntimeError(f'refusing to overwrite {path}')


def setup():
    LIB.mkdir(parents=True)
    ROOT.mkdir(mode=0o755)
    CONFIG.mkdir(mode=0o755)
    RUN.mkdir(mode=0o750)
    os.chown(RUN, 0, pwd.getpwnam('t4panel-agent').pw_gid)
    for path in (SOURCE / 'scripts').glob('*.py'):
        shutil.copyfile(path, LIB / path.name)
    shutil.copyfile(SOURCE / 'deploy/t4panel-git-history-control.py', LIB / 't4panel-git-history-control.py')
    for name in ('t4panel-git-history.socket', 't4panel-git-history@.service'):
        shutil.copyfile(SOURCE / 'deploy' / name, UNIT / name)
    python = os.environ.get('T4PANEL_TEST_PYTHON')
    if python:
        library = os.environ.get('T4PANEL_TEST_PYTHON_LIB', '')
        if (not Path(python).is_absolute() or not Path(library).is_absolute()
                or any(char.isspace() for char in python + library)):
            raise ValueError('invalid fixture Python path')
        unit = UNIT / 't4panel-git-history@.service'
        content = unit.read_text().replace('ExecStart=/usr/bin/python3 ', f'ExecStart={python} ')
        unit.write_text(content.replace('[Service]\n', f'[Service]\nEnvironment=LD_LIBRARY_PATH={library}\n'))
    (UNIT / 't4panel-agent.service').write_text('[Service]\nType=oneshot\nExecStart=/bin/true\nRemainAfterExit=yes\n')
    path = CONFIG / 'git-history.json'
    path.write_text(json.dumps({'schema': 1, 'worktreeRoot': '/t4panel',
                                'bots': {bot: 't4b' + bot for bot in (BOT, THIRD)}}))
    path.chmod(0o600)
    tree = ROOT / BOT
    tree.mkdir(mode=0o700)
    user = pwd.getpwnam('t4b' + BOT)
    os.chown(tree, user.pw_uid, user.pw_gid)
    peer = ROOT / '8973044179'
    peer.mkdir(mode=0o700)
    peer_user = pwd.getpwnam('t4b8973044179')
    os.chown(peer, peer_user.pw_uid, peer_user.pw_gid)
    (peer / 'secret').write_text('isolated fixture')
    env = {'PATH': '/usr/bin:/bin', 'HOME': '/nonexistent', 'GIT_CONFIG_NOSYSTEM': '1',
           'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_AUTHOR_NAME': 'Owner', 'GIT_AUTHOR_EMAIL': 'a@example.invalid',
           'GIT_COMMITTER_NAME': 'Owner', 'GIT_COMMITTER_EMAIL': 'a@example.invalid'}
    (tree / 'tracked.txt').write_text('committed fixture')
    for args in (('init', '-q'), ('add', 'tracked.txt'), ('commit', '-q', '-m', 'socket fixture')):
        subprocess.run(['/usr/bin/git', '-C', str(tree), *args], env=env, user=user.pw_uid,
                       group=user.pw_gid, extra_groups=(), check=True, capture_output=True)
    (tree / 'untracked.txt').write_text('synthetic untracked file')
    third = ROOT / THIRD
    third.mkdir(mode=0o700)
    third_user = pwd.getpwnam('t4b' + THIRD)
    os.chown(third, third_user.pw_uid, third_user.pw_gid)
    for args in (('init', '-q'), ('commit', '-q', '--allow-empty', '-m', 'third fixture')):
        subprocess.run(['/usr/bin/git', '-C', str(third), *args], env=env, user=third_user.pw_uid,
                       group=third_user.pw_gid, extra_groups=(), check=True, capture_output=True)
    command('systemctl', 'daemon-reload')
    command('systemctl', 'start', 't4panel-git-history.socket')


def query(user, *, changes=False, selection=None):
    request = ({'botId': BOT, 'action': 'preview', **selection} if selection else
               {'botId': BOT, 'action': 'changes'} if changes else {'botId': BOT, 'cursor': None})
    program = """import json,socket
s=socket.socket(socket.AF_UNIX); s.settimeout(25); s.connect('/run/t4panel-lifecycle/git-history.sock')
s.sendall((json.dumps(REQUEST)+'\\n').encode()); s.shutdown(socket.SHUT_WR)
f=s.makefile('rb'); print(f.readline().decode())
""".replace('REQUEST', repr(request))
    return subprocess.run(['runuser', '-u', user, '--', '/usr/bin/python3', '-c', program],
                          capture_output=True, text=True, timeout=30)


def verify_runtime_limit(module, original):
    wrapper = LIB / 'test-git-history-hang.py'
    wrapper.write_text('#!/usr/bin/python3\nimport subprocess,sys,time\n'
                       "subprocess.Popen(['/usr/bin/sleep','60'],start_new_session=True)\n"
                       "print('fixture Git child started',file=sys.stderr,flush=True)\ntime.sleep(60)\n")
    wrapper.chmod(0o755)
    module.write_text(original.replace("'/usr/bin/git'", repr(str(wrapper))).replace('else subprocess.DEVNULL', 'else None'))
    unit = UNIT / 't4panel-git-history@.service'
    content = unit.read_text()
    assert 'RuntimeMaxSec=30' in content
    unit.write_text(content.replace('RuntimeMaxSec=30', 'RuntimeMaxSec=3'))
    command('systemctl', 'daemon-reload')
    started = time.monotonic()
    query('t4panel-agent')
    assert 2 <= time.monotonic() - started < 12
    journal = command('journalctl', '-u', 't4panel-git-history@*', '-n', '100', '--no-pager')
    assert 'fixture Git child started' in journal
    uid = str(pwd.getpwnam('t4b' + BOT).pw_uid)
    for _ in range(50):
        running = subprocess.run(['pgrep', '-u', uid, '-x', 'sleep'], capture_output=True)
        if running.returncode == 1:
            break
        time.sleep(0.1)
    else:
        raise AssertionError('Git child survived the service time limit')
    module.write_text(original)
    unit.write_text(content)
    command('systemctl', 'daemon-reload')
    assert json.loads(query('t4panel-agent').stdout)['ok']


def verify_agent(binary):
    agent_path = LIB / 'fixture-agent'
    shutil.copyfile(binary, agent_path)
    agent_path.chmod(0o755)
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0))
        port = reservation.getsockname()[1]
    key = b'k' * 32
    env = {'PATH': '/usr/bin:/bin', 'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}',
           'T4PANEL_AGENT_TOKEN': 'a' * 64, 'T4PANEL_AGENT_ZONE': 'pizza',
           'T4PANEL_AGENT_GRANT_KEY': key.hex(), 'T4PANEL_AGENT_FILE_ROOT': str(ROOT)}
    user = pwd.getpwnam('t4panel-agent')
    process = subprocess.Popen([str(agent_path), 'serve'], env=env, cwd='/', user=user.pw_uid,
                               group=user.pw_gid, extra_groups=(), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(100):
            try:
                status, body = agent_request(port, BOT, key)
                break
            except OSError:
                if process.poll() is not None:
                    raise RuntimeError('fixture agent exited before startup')
                time.sleep(0.05)
        else:
            raise RuntimeError('fixture agent did not start')
        result = json.loads(body)
        assert status == 200 and result['botId'] == BOT and result['commits'][0]['subject'] == 'socket fixture'
        assert result['truncated'] is False
        selection = {'commit': result['commits'][0]['id'], 'path': 'tracked.txt'}
        preview_status, preview_body = agent_request(port, BOT, key, endpoint='preview', selection=selection)
        assert preview_status == 200 and json.loads(preview_body)['content'] == 'Y29tbWl0dGVkIGZpeHR1cmU='
        assert agent_request(port, THIRD, key, endpoint='preview', selection=selection)[0] == 401
        assert agent_request(port, '8973044179', key)[0] == 401
        third_status, third_body = agent_request(port, THIRD, key, path_bot=THIRD)
        assert third_status == 200 and json.loads(third_body)['commits'][0]['subject'] == 'third fixture'
        assert agent_request(port, BOT, key, path_bot=THIRD)[0] == 401
        assert agent_request(port, UNCONFIGURED, key, path_bot=UNCONFIGURED)[0] == 503
        change_status, change_body = agent_request(port, BOT, key, endpoint='changes')
        assert change_status == 200 and json.loads(change_body)['changes'][0]['path'] == 'untracked.txt'
        assert agent_request(port, THIRD, key, endpoint='changes')[0] == 401
        assert agent_request(port, UNCONFIGURED, key, path_bot=UNCONFIGURED, endpoint='changes')[0] == 503
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        process.stderr.close()


def agent_request(port, bot, key, *, path_bot=BOT, endpoint='history', selection=None):
    now = int(time.time())
    claims = f'zone:{bot}:pizza:{now + 1800}:{now + 3600}'
    token = claims + '.' + hmac.new(key, claims.encode(), hashlib.sha256).hexdigest()
    connection = HTTPConnection('127.0.0.1', port, timeout=25)
    try:
        headers = {'Authorization': 'Bearer ' + token}
        if selection is not None:
            headers['Content-Type'] = 'application/json'
        connection.request('POST' if selection is not None else 'GET', f'/v1/git/{path_bot}/{endpoint}',
                           body=json.dumps(selection) if selection is not None else None, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def cleanup():
    subprocess.run(['systemctl', 'stop', 't4panel-git-history.socket', 't4panel-agent.service'],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for name in ('t4panel-git-history.socket', 't4panel-git-history@.service', 't4panel-agent.service'):
        (UNIT / name).unlink(missing_ok=True)
    subprocess.run(['systemctl', 'daemon-reload'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for path in (LIB, ROOT, CONFIG, RUN):
        shutil.rmtree(path, ignore_errors=True)


if __name__ == '__main__':
    if os.geteuid() != 0:
        raise SystemExit('requires root on a disposable systemd runner')
    ensure_clean()
    try:
        setup()
        response = query('t4panel-agent')
        if response.returncode != 0:
            raise AssertionError('authorized socket client failed: ' + response.stderr)
        result = json.loads(response.stdout)
        assert result['ok'] and result['data']['commits'][0]['subject'] == 'socket fixture'
        assert query('t4b8973044179').returncode != 0
        if len(sys.argv) == 2:
            verify_agent(str(Path(sys.argv[1]).resolve()))
        elif len(sys.argv) != 1:
            raise ValueError('usage: test-git-history-systemd.py [AGENT_BINARY]')
        # A second request uses an instrumented Git executable to check the child's exact privileges.
        wrapper = LIB / 'test-git-history-child.py'
        wrapper.chmod(0o755)
        module = LIB / 't4panel_git_exec.py'
        original = module.read_text()
        content = original.replace("'/usr/bin/git'", repr(str(wrapper)))
        module.write_text(content.replace('else subprocess.DEVNULL', 'else None'))
        checked = json.loads(query('t4panel-agent').stdout)
        assert checked['ok'] and checked['data']['commits'][0]['subject'] == 'socket fixture'
        status = json.loads(query('t4panel-agent', changes=True).stdout)
        assert status['ok'] and status['data']['changes'][0]['path'] == 'untracked.txt'
        selection = {'commit': checked['data']['commits'][0]['id'], 'path': 'tracked.txt'}
        preview_result = json.loads(query('t4panel-agent', selection=selection).stdout)
        assert preview_result['ok'] and preview_result['data']['content'] == 'Y29tbWl0dGVkIGZpeHR1cmU='
        verify_runtime_limit(module, original)
        print('systemd socket activation, agent access, peer denial and runtime identity passed')
    except Exception:
        subprocess.run(['journalctl', '-u', 't4panel-git-history@*', '-n', '80', '--no-pager'], check=False)
        raise
    finally:
        cleanup()
