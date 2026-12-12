#!/usr/bin/env python3
"""Exercise session-state transfer between disposable, access-fenced agents."""
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from t4panel_session_transfer_capability import verify as verify_capability


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TRANSFER = load('session_transfer_fixture', 'test-session-transfer.py')
HTTP = load('session_http_fixture', 'test-session-revocation-http.py')
BOT, PEER = TRANSFER.BOT, TRANSFER.PEER
ACCOUNT = TRANSFER.ACCOUNT


@contextmanager
def agent(binary, state, gate, zone):
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0))
        port = reservation.getsockname()[1]
    env = {'PATH': '/usr/bin:/bin', 'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}',
           'T4PANEL_AGENT_TOKEN': 'a' * 64, 'T4PANEL_AGENT_ZONE': zone,
           'T4PANEL_AGENT_GRANT_KEY': HTTP.FIXTURE.KEY.hex(),
           'T4PANEL_AGENT_REVOCATION_ROOT': str(state), 'T4PANEL_AGENT_ACCESS_GATE_ROOT': str(gate)}
    process = subprocess.Popen([binary, 'serve'], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               user=ACCOUNT.pw_uid, group=ACCOUNT.pw_gid, extra_groups=[])
    try:
        for _ in range(100):
            try:
                HTTP.FIXTURE.request(port, 'GET', f'/v1/read-access/{BOT}/files', 'invalid')
                break
            except OSError:
                if process.poll() is not None:
                    raise RuntimeError('fixture agent exited')
                time.sleep(.05)
        else:
            raise RuntimeError('fixture agent did not start')
        status, _ = HTTP.FIXTURE.request(port, 'GET', '/v1/capabilities/session-transfer-fence', 'invalid')
        assert status == 401
        status, body = HTTP.FIXTURE.request(port, 'GET', '/v1/capabilities/session-transfer-fence', 'a' * 64)
        assert status == 200 and json.loads(body) == {'version': 1, 'sessionGateRecheck': True}
        verify_capability(process.pid)
        yield port
    finally:
        HTTP.stop(process)


def session(port, bot, zone):
    now = int(time.time())
    grant = HTTP.FIXTURE.token(f'exchange:{bot}:{zone}:{now + 30}:{now + 28800}')
    status, payload = HTTP.FIXTURE.request(port, 'POST', '/v1/session/refresh', grant)
    assert status == 200
    return json.loads(payload)['accessToken']


def translated(token, target):
    claims = token.split('.')[0].split(':')
    assert len(claims) == 5 and claims[0] == 'zone'
    claims[2] = target
    return HTTP.FIXTURE.token(':'.join(claims))


def exercise(binary, root):
    source, target = TRANSFER.fixture(root, 'source'), TRANSFER.fixture(root, 'target')
    for path in (root, root / 'source', root / 'target'):
        path.chmod(0o755)
    for bot in (BOT, PEER):
        (source[2] / (bot + '.denied')).unlink()
    (target[2] / (PEER + '.denied')).unlink()
    with agent(binary, source[0], source[2], TRANSFER.SOURCE) as old:
        first = session(old, BOT, TRANSFER.SOURCE)
        peer = session(old, PEER, TRANSFER.SOURCE)
        assert HTTP.FIXTURE.request(old, 'POST', '/v1/session/revoke', first)[0] == 200
        assert HTTP.FIXTURE.request(old, 'POST', '/v1/session/refresh', first)[0] == 401
        assert HTTP.FIXTURE.request(old, 'POST', '/v1/session/refresh', peer)[0] == 200
        marker = source[2] / (BOT + '.denied')
        marker.touch(mode=0o644)
        marker.chmod(0o644)
        raw = TRANSFER.export(source)
        with agent(binary, target[0], target[2], TRANSFER.TARGET) as new:
            peer_target = session(new, PEER, TRANSFER.TARGET)
            assert HTTP.FIXTURE.request(new, 'POST', '/v1/session/refresh', translated(first, TRANSFER.TARGET))[0] == 401
            assert TRANSFER.merge(target, raw)['changed']
            (target[2] / (BOT + '.denied')).unlink()
            assert HTTP.FIXTURE.request(new, 'POST', '/v1/session/refresh', translated(first, TRANSFER.TARGET))[0] == 401
            assert HTTP.FIXTURE.request(new, 'POST', '/v1/session/refresh', peer_target)[0] == 200
            HTTP.next_second()
            fresh = session(new, BOT, TRANSFER.TARGET)
            assert HTTP.FIXTURE.request(new, 'GET', f'/v1/read-access/{BOT}/files', fresh)[0] == 204
        assert HTTP.FIXTURE.request(old, 'POST', '/v1/session/refresh', first)[0] == 401
        assert HTTP.FIXTURE.request(old, 'POST', '/v1/session/refresh', peer)[0] == 200


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true' or len(sys.argv) != 2:
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4-session-transfer-agent-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        exercise(str(binary), root)
    print('fenced source and target agents preserved revocations and peer sessions')


if __name__ == '__main__':
    main()
