#!/usr/bin/env python3
"""Exercise the shipped socket service on an isolated systemd CI runner."""
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess

SOURCE = Path(__file__).resolve().parents[1]
BOT = '8863203143'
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
        if path.exists():
            raise RuntimeError(f'refusing to overwrite {path}')


def setup():
    LIB.mkdir(parents=True)
    ROOT.mkdir(mode=0o755)
    CONFIG.mkdir(mode=0o755)
    RUN.mkdir(mode=0o755)
    for path in (SOURCE / 'scripts').glob('*.py'):
        shutil.copyfile(path, LIB / path.name)
    # Print fixture-only tracebacks to the disposable runner's journal on failure.
    bridge = (SOURCE / 'deploy/t4panel-git-history-control.py').read_text()
    bridge = bridge.replace("print('t4panel Git history request failed', file=sys.stderr)",
                            'import traceback; traceback.print_exc(file=sys.stderr)')
    bridge = bridge.replace('serve(connection)',
                            "print('fixture status:', *[line.strip() for line in open('/proc/self/status') "
                            "if line.startswith(('Uid:', 'Gid:', 'Groups:', 'Cap', 'NoNewPrivs:', 'Seccomp:'))], "
                            "'uidmap:', open('/proc/self/uid_map').read(), "
                            "'gidmap:', open('/proc/self/gid_map').read(), "
                            "'setgroups:', open('/proc/self/setgroups').read(), file=sys.stderr); serve(connection)")
    (LIB / 't4panel-git-history-control.py').write_text(bridge)
    for name in ('t4panel-git-history.socket', 't4panel-git-history@.service'):
        shutil.copyfile(SOURCE / 'deploy' / name, UNIT / name)
    (UNIT / 't4panel-agent.service').write_text('[Service]\nType=oneshot\nExecStart=/bin/true\nRemainAfterExit=yes\n')
    path = CONFIG / 'git-history.json'
    path.write_text(json.dumps({'schema': 1, 'worktreeRoot': '/t4panel', 'bots': {BOT: 't4b' + BOT}}))
    path.chmod(0o600)
    tree = ROOT / BOT
    tree.mkdir(mode=0o700)
    user = pwd.getpwnam('t4b' + BOT)
    os.chown(tree, user.pw_uid, user.pw_gid)
    env = {'PATH': '/usr/bin:/bin', 'HOME': '/nonexistent', 'GIT_CONFIG_NOSYSTEM': '1',
           'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_AUTHOR_NAME': 'Owner', 'GIT_AUTHOR_EMAIL': 'a@example.invalid',
           'GIT_COMMITTER_NAME': 'Owner', 'GIT_COMMITTER_EMAIL': 'a@example.invalid'}
    for args in (('init', '-q'), ('commit', '-q', '--allow-empty', '-m', 'socket fixture')):
        subprocess.run(['/usr/bin/git', '-C', str(tree), *args], env=env, user=user.pw_uid,
                       group=user.pw_gid, extra_groups=(), check=True, capture_output=True)
    command('systemctl', 'daemon-reload')
    command('systemctl', 'start', 't4panel-git-history.socket')


def query(user):
    program = """import json,socket
s=socket.socket(socket.AF_UNIX); s.settimeout(25); s.connect('/run/t4panel-lifecycle/git-history.sock')
s.sendall((json.dumps({'botId':'8863203143','cursor':None})+'\\n').encode()); s.shutdown(socket.SHUT_WR)
f=s.makefile('rb'); print(f.readline().decode())
"""
    return subprocess.run(['runuser', '-u', user, '--', '/usr/bin/python3', '-c', program],
                          capture_output=True, text=True, timeout=30)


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
        assert command('systemctl', 'show', '-p', 'PrivateNetwork', '--value', 't4panel-git-history@.service') == 'yes'
        print('systemd socket activation, agent access, peer denial and runtime identity passed')
    except Exception:
        subprocess.run(['journalctl', '-u', 't4panel-git-history@*', '-n', '80', '--no-pager'], check=False)
        raise
    finally:
        cleanup()
