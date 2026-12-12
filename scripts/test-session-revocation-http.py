#!/usr/bin/env python3
"""Exercise durable session revocation against a disposable local zone agent."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIXTURE = load('access_gate_http_fixture', 'test-access-gate-http.py')
PROVISION = load('provision_session_revocation', 'provision-session-revocation.py')
FIRST, PEER = FIXTURE.BOTS


def start(binary, root, epoch_root=None):
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0))
        port = reservation.getsockname()[1]
    env = {key: value for key, value in os.environ.items() if not key.startswith('T4PANEL_AGENT_')}
    env.update({'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}', 'T4PANEL_AGENT_TOKEN': 'a' * 64,
                'T4PANEL_AGENT_ZONE': 'pizza', 'T4PANEL_AGENT_GRANT_KEY': FIXTURE.KEY.hex()})
    if root is not None:
        env['T4PANEL_AGENT_REVOCATION_ROOT'] = str(root)
    if epoch_root is not None:
        env['T4PANEL_AGENT_ACCESS_EPOCH_ROOT'] = str(epoch_root)
    process = subprocess.Popen([binary, 'serve'], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    for _ in range(100):
        try:
            FIXTURE.request(port, 'GET', '/v1/read-access/' + FIRST + '/files', 'invalid')
            return process, port
        except OSError:
            if process.poll() is not None:
                raise RuntimeError('agent exited before startup')
            time.sleep(.05)
    raise RuntimeError('agent did not start')


def stop(process):
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)
    if process.stderr:
        process.stderr.close()


def exchange(port, bot, epoch=None):
    now = int(time.time())
    kind = f'exchange:{bot}:pizza' if epoch is None else f'exchange2:{bot}:pizza:{epoch}'
    grant = FIXTURE.token(f'{kind}:{now + 30}:{now + 28800}')
    status, payload = FIXTURE.request(port, 'POST', '/v1/session/refresh', grant)
    assert status == 200
    return grant, json.loads(payload)['accessToken']


def next_second():
    before = int(time.time())
    while int(time.time()) <= before:
        time.sleep(.03)


def exercise(binary, root):
    process, port = start(binary, root)
    try:
        first_grant, first = exchange(port, FIRST)
        _, peer = exchange(port, PEER)
        assert FIXTURE.request(port, 'POST', '/v1/session/revoke', first_grant)[0] == 401
        assert FIXTURE.request(port, 'GET', f'/v1/read-access/{FIRST}/files', first)[0] == 204
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(lambda _: FIXTURE.request(port, 'POST', '/v1/session/revoke', first)[0], range(2)))
        assert statuses.count(200) == 1 and all(code in (200, 401, 503) for code in statuses)
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', first)[0] == 401
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', first_grant)[0] == 401
        assert FIXTURE.request(port, 'GET', f'/v1/read-access/{FIRST}/files', first)[0] == 401
        assert FIXTURE.request(port, 'GET', f'/v1/read-access/{PEER}/files', peer)[0] == 204
        next_second()
        _, fresh = exchange(port, FIRST)
        assert FIXTURE.request(port, 'GET', f'/v1/read-access/{FIRST}/files', fresh)[0] == 204
    finally:
        stop(process)
    return first, peer


def restart_check(binary, root, seals, first, peer):
    process, port = start(binary, root)
    try:
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', first)[0] == 401
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', peer)[0] == 200
        peer_lock = root / (PEER + '.lock')
        held_lock = root / (PEER + '.lock-held')
        peer_lock.rename(held_lock)
        try:
            assert FIXTURE.request(port, 'POST', '/v1/session/refresh', peer)[0] == 401
            assert FIXTURE.request(port, 'POST', '/v1/session/revoke', peer)[0] == 401
        finally:
            held_lock.rename(peer_lock)
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', peer)[0] == 200
        (root / (FIRST + '.cutoff')).unlink()
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', first)[0] == 401
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', peer)[0] == 200
        try:
            PROVISION.provision(root, FIRST, os.geteuid(), os.getegid(), seals=seals)
        except RuntimeError:
            pass
        else:
            raise AssertionError('missing revoked cutoff was reset')
        (root / (FIRST + '.lock')).unlink()
        try:
            PROVISION.provision(root, FIRST, os.geteuid(), os.getegid(), seals=seals)
        except RuntimeError:
            pass
        else:
            raise AssertionError('missing revoked state was reset')
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', peer)[0] == 200
    finally:
        stop(process)


def epoch_check(binary, parent):
    root, epochs = parent / 'epoch-revocations', parent / 'epochs'
    seals = parent / 'epoch-seals'
    root.mkdir(mode=0o700)
    epochs.mkdir(mode=0o755)
    seals.mkdir(mode=0o700)
    for bot in (FIRST, PEER):
        PROVISION.provision(root, bot, os.geteuid(), os.getegid(), seals=seals)
        (epochs / (bot + '.epoch')).write_text('1\n')
        (epochs / (bot + '.epoch')).chmod(0o644)
    process, port = start(binary, root, epochs)
    try:
        _, first = exchange(port, FIRST, 1)
        _, peer = exchange(port, PEER, 1)
        assert FIXTURE.request(port, 'POST', '/v1/session/revoke', first)[0] == 200
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', first)[0] == 401
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', peer)[0] == 200
        next_second()
        _, fresh = exchange(port, FIRST, 1)
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', fresh)[0] == 200
    finally:
        stop(process)


def clock_rollback_check(binary, parent):
    root, seals = parent / 'clock-revocations', parent / 'clock-seals'
    root.mkdir(mode=0o700)
    seals.mkdir(mode=0o700)
    for bot in (FIRST, PEER):
        PROVISION.provision(root, bot, os.geteuid(), os.getegid(), seals=seals)
    process, port = start(binary, root)
    try:
        _, first = exchange(port, FIRST)
        _, peer = exchange(port, PEER)
        latest = int(time.time()) + 90
        (root / (FIRST + '.cutoff')).write_text(f'0 {latest}\n')
        assert FIXTURE.request(port, 'POST', '/v1/session/revoke', first)[0] == 200
        cutoff, observed = map(int, (root / (FIRST + '.cutoff')).read_text().split())
        assert cutoff == observed == latest
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', first)[0] == 401
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', peer)[0] == 200
    finally:
        stop(process)
    process, port = start(binary, root)
    try:
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', first)[0] == 401
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', peer)[0] == 200
    finally:
        stop(process)


def run(binary):
    with tempfile.TemporaryDirectory(prefix='t4panel-session-revoke-') as name:
        root = Path(name) / 'revocations'
        seals = Path(name) / 'seals'
        root.mkdir(mode=0o700)
        seals.mkdir(mode=0o700)
        for bot in (FIRST, PEER):
            assert PROVISION.provision(root, bot, os.geteuid(), os.getegid(), seals=seals)['cutoff'] == 0
            assert PROVISION.provision(root, bot, os.geteuid(), os.getegid(), seals=seals)['cutoff'] == 0
        first, peer = exercise(binary, root)
        assert PROVISION.provision(root, FIRST, os.geteuid(), os.getegid(), seals=seals)['cutoff'] > 0
        seal = seals / (PEER + '.seal')
        original = seal.read_bytes()
        seal.write_bytes(b'bad\n')
        try:
            try:
                PROVISION.provision(root, PEER, os.geteuid(), os.getegid(), seals=seals)
            except ValueError:
                pass
            else:
                raise AssertionError('malformed enrollment seal was accepted')
        finally:
            seal.write_bytes(original)
        restart_check(binary, root, seals, first, peer)
        epoch_check(binary, Path(name))
        clock_rollback_check(binary, Path(name))
        process, port = start(binary, None)
        try:
            _, session = exchange(port, FIRST)
            assert FIXTURE.request(port, 'POST', '/v1/session/revoke', session)[0] == 501
            assert FIXTURE.request(port, 'POST', '/v1/session/refresh', session)[0] == 200
        finally:
            stop(process)
    print('durable bot-scoped session revocation, restart, races and peer isolation passed')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: test-session-revocation-http.py AGENT_BINARY')
    run(str(Path(sys.argv[1]).resolve()))
