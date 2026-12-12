"""Disposable MariaDB checks for first tracked-write enablement."""
import fcntl
import importlib.util
import json
import subprocess
import time
from pathlib import Path
from threading import Thread


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


DATABASE = load('journal_enable_database_fixture', 'test-mutation-fence-http.py')


def configure(path, bot, socket):
    lines = path.read_text().splitlines(keepends=True)
    binding = json.dumps({bot: [str(socket), 'fence_test', 'fence', 'fixture']}, separators=(',', ':'))
    replacement = f"T4PANEL_AGENT_DATABASES='{binding}'\n"
    result = [replacement if line.startswith('T4PANEL_AGENT_DATABASES=') else line for line in lines]
    if result.count(replacement) != 1:
        raise RuntimeError('invalid fixture database environment')
    path.write_text(''.join(result)); path.chmod(0o600)


def drain(upgrade, base, fences, client):
    subprocess.run(client + ['-e', 'CREATE TRIGGER fence_test.slow_update BEFORE UPDATE ON '
                            'fence_test.items FOR EACH ROW SET @slow = SLEEP(8)'], check=True)
    result = []
    def edit():
        result.append(upgrade.call(base, 'PUT', f'/v1/database/{upgrade.BOT}', upgrade.session(upgrade.BOT),
                      {'table': 'items', 'column': 'value', 'key': '1', 'expected': 'initial', 'value': 'slow'}))
    thread = Thread(target=edit, daemon=True); thread.start(); thread.join(timeout=5)
    if thread.is_alive() or not result or result[0][0] != 503:
        raise AssertionError('slow write did not reach its timeout')
    with (fences / (upgrade.BOT + '.lock')).open('rb') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            raise AssertionError('timed-out write released its mutation fence')
        for _ in range(150):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(.1)
        else:
            raise AssertionError('completed write did not release its mutation fence')
    subprocess.run(client + ['-e', 'DROP TRIGGER fence_test.slow_update'], check=True)
    output = subprocess.check_output(client + ['-N', '-e', 'SELECT value FROM fence_test.items WHERE id=1'])
    assert output.strip() == b'slow'


def tracked(upgrade, base, client, create=False):
    token, operation = upgrade.session(upgrade.BOT), 'a' * 32
    path = f'/v1/database/{upgrade.BOT}/writes'
    request = {'operationId': operation, 'sql': "UPDATE items SET value='tracked' WHERE id=1", 'confirmWrite': True}
    if create:
        assert upgrade.call(base, 'POST', path, token, request)[0] == 202
    for _ in range(100):
        code, body, _ = upgrade.call(base, 'GET', path + '/' + operation, token)
        if code == 200 and json.loads(body)['status'] == 'completed':
            break
        time.sleep(.1)
    else:
        raise RuntimeError('tracked database operation did not complete')
    code, body, _ = upgrade.call(base, 'POST', path, token, request)
    assert code == 202 and json.loads(body)['status'] == 'completed'
    request['sql'] = 'DELETE FROM items'
    assert upgrade.call(base, 'POST', path, token, request)[0] == 409
    assert upgrade.call(base, 'GET', path + '/' + operation, upgrade.session(upgrade.PEER))[0] == 401
    output = subprocess.check_output(client + ['-N', '-e', 'SELECT value FROM fence_test.items WHERE id=1'])
    assert output.strip() == b'tracked'
