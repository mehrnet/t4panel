#!/usr/bin/env python3
"""Exercise synthetic browser traffic through a temporary Cloudflare tunnel."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BOT = '8863203143'
PEER = '8973044179'
ORIGIN = 'https://t4panel.mehrnet.com'


class ProbeError(Exception):
    pass


def require(condition, label):
    if not condition:
        raise ProbeError(label)


def request(base, method, path, token=None, body=None, headers=None, timeout=15):
    values = {'Origin': ORIGIN, **(headers or {})}
    if token:
        values['Authorization'] = 'Bearer ' + token
    payload = None if body is None else json.dumps(body).encode()
    if payload is not None:
        values['Content-Type'] = 'application/json'
    try:
        response = urlopen(Request(base + path, data=payload, headers=values, method=method), timeout=timeout)
    except HTTPError as error:
        response = error
    with response:
        content = response.read(1024 * 1024 + 1)
        require(len(content) <= 1024 * 1024, 'oversized response')
        return response.status, response.headers, content


def signature(claims, key):
    return claims + '.' + hmac.new(key, claims.encode(), hashlib.sha256).hexdigest()


def check_browser(base, key, tree):
    path = f'/v1/files/{BOT}/fixture.txt'
    preflight = {'Access-Control-Request-Method': 'PUT', 'Access-Control-Request-Headers': 'authorization,content-type'}
    code, headers, _ = request(base, 'OPTIONS', path, headers=preflight)
    require(code == 204 and headers.get('Access-Control-Allow-Origin') == ORIGIN, 'preflight or CORS')
    now = int(time.time())
    grant = signature(f'exchange:{BOT}:fixture:{now + 30}:{now + 28800}', key)
    peer_grant = signature(f'exchange:{PEER}:fixture:{now + 30}:{now + 28800}', key)
    code, headers, raw = request(base, 'POST', '/v1/session/refresh', token=grant)
    require(code == 200 and headers.get('Access-Control-Allow-Origin') == ORIGIN
            and 'no-store' in headers.get('Cache-Control', ''), 'session exchange')
    session = json.loads(raw)['accessToken']
    code, _, raw = request(base, 'POST', '/v1/session/refresh', token=session)
    require(code == 200, 'direct session refresh')
    session = json.loads(raw)['accessToken']
    code, headers, _ = request(base, 'OPTIONS', '/v1/session/revoke',
                               headers={'Access-Control-Request-Method': 'POST',
                                        'Access-Control-Request-Headers': 'authorization'})
    require(code == 204 and headers.get('Access-Control-Allow-Origin') == ORIGIN, 'revocation preflight')
    code, _, raw = request(base, 'POST', '/v1/session/refresh', token=peer_grant)
    require(code == 200, 'peer session exchange')
    peer_session = json.loads(raw)['accessToken']
    code, _, raw = request(base, 'GET', path, token=session)
    require(code == 200 and json.loads(raw)['text'] == 'original', 'authenticated file read')
    require(request(base, 'GET', path)[0] == 401, 'anonymous access')
    require(request(base, 'GET', f'/v1/files/{PEER}/fixture.txt', token=session)[0] == 401, 'cross-bot access')
    require(request(base, 'PUT', path, token=session, body={'expected': 'original', 'text': 'updated'})[0] == 200,
            'file save')
    require(request(base, 'PUT', path, token=session, body={'expected': 'original', 'text': 'stale'})[0] == 409,
            'stale file save')
    require((tree / 'fixture.txt').read_text() == 'updated', 'file content')
    require(request(base, 'GET', '/not-a-t4panel-route')[0] == 404, 'unexposed route')
    code, headers, raw = request(base, 'POST', '/v1/session/revoke', token=session)
    require(code == 200 and headers.get('Access-Control-Allow-Origin') == ORIGIN
            and json.loads(raw).get('ok') is True, 'authenticated session revocation')
    require(request(base, 'POST', '/v1/session/refresh', token=session)[0] == 401, 'revoked session refresh')
    require(request(base, 'GET', path, token=session)[0] == 401, 'revoked session access')
    require(request(base, 'POST', '/v1/session/refresh', token=peer_session)[0] == 200, 'peer session preserved')


def wait_agent(process, token):
    for _ in range(100):
        require(process.poll() is None, 'fixture agent exited')
        try:
            if request('http://127.0.0.1:7310', 'GET', '/v1/capabilities', token=token)[0] == 200:
                return
        except (OSError, URLError):
            pass
        time.sleep(.1)
    raise ProbeError('fixture agent did not start')


def tunnel_url(process, log):
    for _ in range(900):
        require(process.poll() is None, f'quick tunnel exited (code {process.returncode})')
        text = os.pread(log.fileno(), 65536, 0).decode('utf-8', 'replace')
        match = re.search(r'https://[a-z0-9-]+\.trycloudflare\.com', text)
        if match:
            return match.group()
        time.sleep(.1)
    raise ProbeError('quick tunnel did not become ready')


def diagnostics(label, log):
    text = os.pread(log.fileno(), 65536, 0).decode('utf-8', 'replace').lower()
    checks = {
        'rate-limited': r'\b429\b|too many requests',
        'upstream-5xx': r'\b50[0234]\b|service unavailable|bad gateway',
        'dns-error': r'no such host|server misbehaving|dns.*(error|fail)',
        'network-error': r'connection refused|connection reset|network is unreachable|i/o timeout|deadline exceeded',
        'tls-error': r'x509|tls handshake|certificate.*(invalid|expired)',
        'tunnel-registered': r'registered tunnel connection',
        'error-reported': r'\berr\b|\berror\b',
    }
    events = [name for name, pattern in checks.items() if re.search(pattern, text)]
    print(f'{label} diagnostics: {", ".join(events) if events else "no recognized event"}', file=sys.stderr)


def wait_proxy(process, base, seconds, peer=None):
    last = 'no response'
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        require(process.poll() is None, f'proxy exited (code {process.returncode})')
        require(peer is None or peer.poll() is None, 'local proxy exited')
        try:
            remaining = max(.1, deadline - time.monotonic())
            code, _, _ = request(base, 'OPTIONS', '/v1/session/refresh', timeout=min(3, remaining))
            if code == 204:
                return
            last = f'HTTP {code}'
        except (OSError, URLError) as error:
            last = type(error).__name__
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    raise ProbeError(f'proxy did not become ready ({last})')


def launch(args, env, log, processes):
    process = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
    processes.append(process)
    return process


def exercise(binary, cloudflared, root):
    parent, snapshot = root / 'trees', root / 'snapshot'
    revocations = root / 'revocations'
    revocations.mkdir(mode=0o700)
    for bot in (BOT, PEER):
        (revocations / (bot + '.lock')).touch(mode=0o600)
        state = revocations / (bot + '.cutoff')
        state.write_text(f'0 {int(time.time())}\n')
        state.chmod(0o600)
    tree = parent / BOT
    tree.mkdir(parents=True)
    (parent / '.t4panel-agent-staging').mkdir(mode=0o700)
    snapshot.mkdir()
    (tree / 'fixture.txt').write_text('original')
    token, key = secrets.token_hex(32), secrets.token_bytes(32)
    env = {'PATH': '/usr/bin:/bin', 'T4PANEL_AGENT_LISTEN': '127.0.0.1:7310',
           'T4PANEL_AGENT_TOKEN': token, 'T4PANEL_AGENT_ZONE': 'fixture', 'T4PANEL_AGENT_GRANT_KEY': key.hex(),
           'T4PANEL_AGENT_REVOCATION_ROOT': str(revocations),
           'T4PANEL_AGENT_FILE_ROOT': str(snapshot), 'T4PANEL_AGENT_WORKTREE_PARENT': str(parent),
           'T4PANEL_AGENT_PILOT_WORKTREE': str(tree)}
    processes = []
    with tempfile.TemporaryFile() as logs, tempfile.TemporaryFile() as tunnel_logs:
        try:
            agent = launch([binary, 'serve'], env, logs, processes)
            wait_agent(agent, token)
            template = Path(__file__).resolve().parents[1] / 'deploy/Caddyfile.zone-browser'
            caddyfile = root / 'Caddyfile'
            caddyfile.write_text('{\n admin off\n}\n' + template.read_text())
            caddy_env = {**os.environ, 'T4PANEL_ZONE_BROWSER_SITE': 'http://:18443'}
            caddy = launch(['/usr/bin/caddy', 'run', '--config', str(caddyfile), '--adapter', 'caddyfile'],
                           caddy_env, logs, processes)
            wait_proxy(caddy, 'http://127.0.0.1:18443', 15)
            tunnel = launch([cloudflared, 'tunnel', '--no-autoupdate', '--protocol', 'http2',
                             '--url', 'http://127.0.0.1:18443'], os.environ.copy(), tunnel_logs, processes)
            base = tunnel_url(tunnel, tunnel_logs)
            wait_proxy(tunnel, base, 120, caddy)
            check_browser(base, key, tree)
        except (ProbeError, OSError, URLError):
            diagnostics('local', logs)
            diagnostics('tunnel', tunnel_logs)
            raise
        finally:
            for process in reversed(processes):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)


def main():
    if os.getenv('GITHUB_ACTIONS') != 'true' or len(sys.argv) != 3:
        raise RuntimeError('requires an isolated GitHub Actions runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-cf-ingress-') as name:
        exercise(str(Path(sys.argv[1]).resolve()), str(Path(sys.argv[2]).resolve()), Path(name))
    print('synthetic HTTPS ingress, CORS, token exchange, bot isolation and conflict handling passed')


if __name__ == '__main__':
    try:
        main()
    except ProbeError as error:
        print('Cloudflare ingress rehearsal failed: ' + str(error), file=sys.stderr)
        raise SystemExit(1)
