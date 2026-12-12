#!/usr/bin/env python3
"""Verify a real synthetic backup and the verifier container's boundaries."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from unittest.mock import patch

import t4panel_backup_auth as auth
import t4panel_backup_build as build
import t4panel_isolated_restore as isolated
import t4panel_stopped_backup_set as backup_set
import t4panel_update_snapshot as snapshot
import t4panel_verify_journal as journal
import test_isolated_backup_key as key_checks
import test_isolated_backup_journal as journal_checks
from t4panel_update_store import UpdateStore

BOT = '8863203143'
PEER = '8973044179'
OP = 'a' * 32
KEY = b'synthetic-only-backup-key-' * 2


def run(args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def reject(action):
    try:
        action()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
        return
    raise AssertionError('unsafe verification request was accepted')


def prepare_tree(root):
    tree = root / 'tree'
    tree.mkdir(mode=0o700)
    (tree / 'config.php').write_text('synthetic private file\n')
    run(['git', 'init', '-q', str(tree)])
    run(['git', '-C', str(tree), 'add', 'config.php'])
    run(['git', '-C', str(tree), '-c', 'user.name=Fixture', '-c',
         'user.email=fixture@example.invalid', 'commit', '-qm', 'initial'])
    sql = root / 'database.sql'
    sql.write_text('CREATE TABLE items (id INT PRIMARY KEY CHECK(id=1), value TEXT); '
                   'INSERT INTO items VALUES (IF(LOAD_FILE("/input/key") IS NULL,1,2), "fixture");\n')
    return tree, sql


def prepare_backup(root):
    tree, sql = prepare_tree(root)
    key = root / 'key'
    key.write_bytes(KEY)
    key.chmod(0o600)
    source = root / (BOT + '-' + OP)
    source.mkdir(mode=0o700)
    bundle = source / 'backup'
    bundle.mkdir(mode=0o700)
    archive = bundle / 'backup.tar.gz'
    build.build(BOT, tree, sql, archive, database='fixture_test')
    with archive.open('rb') as item:
        tag = auth.signature(item, BOT, KEY)
    receipt = {'schema': 1, 'botId': BOT, 'algorithm': 'hmac-sha256', 'tag': tag}
    snapshot._write(bundle / 'receipt.json', (json.dumps(receipt, separators=(',', ':')) + '\n').encode())
    inbox_root = root / 'inbox-source'
    inbox_root.mkdir(mode=0o700)
    UpdateStore.provision(BOT, inbox_root)
    inbox = source / 'inbox'
    inbox.mkdir(mode=0o700)
    store = UpdateStore(BOT, inbox_root)
    try:
        assert store.enqueue({'update_id': 123})
        snapshot._copy(store, inbox)
    finally:
        store.close()
    from t4panel_backup_inventory import summarize
    from t4panel_backup_rows import summarize as summarize_rows
    inventory = summarize(b'baseTables\t6974656D73\n')
    receipt = backup_set.make(source, BOT, OP, KEY, 1700000000,
        defaults={'characterSet': 'utf8mb4', 'collation': 'utf8mb4_unicode_ci'}, base_table_count=1,
        object_inventory=inventory, row_inventory=summarize_rows([('items', 1)]))
    snapshot._write(source / 'set.json', receipt)
    scratch = root / 'scratch'
    scratch.mkdir(mode=0o700)
    return source, key, scratch


def sandbox_probe(source, key, scratch, image, host_secret):
    name, label = 't4panel-verify-' + 'b' * 32, 'b' * 32
    args = isolated.arguments(BOT, OP, source, image, name, scratch / 'probe.cid', label)
    index = args.index(image)
    code = '''import os,socket,pathlib,subprocess,importlib.util
s=dict(x.split(":",1) for x in pathlib.Path("/proc/self/status").read_text().splitlines() if ":" in x)
assert int(s["CapEff"].strip(),16)==0 and s["NoNewPrivs"].strip()=="1"
assert {n for _,n in socket.if_nameindex()}=={"lo"}
assert pathlib.Path("/sys/fs/cgroup/memory.max").read_text().strip()=="1073741824"
assert pathlib.Path("/sys/fs/cgroup/memory.swap.max").read_text().strip()=="0"
assert not pathlib.Path(HOST_SECRET).exists() and not pathlib.Path("/var/run/docker.sock").exists()
assert not pathlib.Path("/input/key").exists()
spec=importlib.util.spec_from_file_location("verifier", "/opt/t4panel/verify-test-bot-backup.py")
verifier=importlib.util.module_from_spec(spec); spec.loader.exec_module(verifier); verifier.protect_process()
child="import os; os.open('/proc/'+str(os.getppid())+'/mem', os.O_RDONLY)"
assert subprocess.run(["/usr/local/bin/python3","-c",child],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode!=0
for p in ("/input/key","/etc/t4panel-probe"):
 try: open(p,"ab").close(); raise AssertionError("read-only path was writable")
 except OSError: pass
p=pathlib.Path("/scratch/probe"); p.write_text("ok"); p.unlink()
try: socket.create_connection(("1.1.1.1",443),timeout=2); raise AssertionError("network available")
except OSError: pass
print("sandbox boundary passed")
'''.replace('HOST_SECRET', repr(str(host_secret)))
    args = args[:index] + ['--entrypoint', '/usr/local/bin/python3', image, '-c', code]
    try:
        identifier = run(args).stdout.decode().strip()
        assert isolated.CONTAINER.fullmatch(identifier)
        details = json.loads(isolated.docker(['inspect', identifier]).stdout)[0]
        settings = details['HostConfig']
        assert settings['Memory'] == settings['MemorySwap'] == 1024 ** 3
        assert settings['PidsLimit'] == 128 and settings['NetworkMode'] == 'none'
        assert {item['Destination'] for item in details['Mounts'] if item['Type'] == 'bind'} == {
            '/input/' + BOT + '-' + OP}
        assert 'size=5g' in settings['Tmpfs']['/scratch'] and 'noexec' in settings['Tmpfs']['/scratch']
        output = isolated.docker(['start', '--attach', identifier]).stdout.decode()
        assert output.strip() == 'sandbox boundary passed'
    finally:
        isolated.terminate(name, label)
        (scratch / 'probe.cid').unlink(missing_ok=True)


def tmpfs_limit_probe(source, key, scratch, image):
    name, label = 't4panel-verify-' + 'c' * 32, 'c' * 32
    args = isolated.arguments(BOT, OP, source, image, name, scratch / 'limit.cid', label)
    option = args.index('/scratch:rw,noexec,nosuid,nodev,size=5g,mode=0700')
    args[option] = args[option].replace('size=5g', 'size=2m')
    index = args.index(image)
    code = '''import errno
try:
 with open("/scratch/fill", "wb", buffering=0) as f:
  for _ in range(32): f.write(b"x" * (256 * 1024))
 raise AssertionError("tmpfs limit was not enforced")
except OSError as error:
 assert error.errno == errno.ENOSPC
print("tmpfs limit passed")
'''
    args = args[:index] + ['--entrypoint', '/usr/local/bin/python3', image, '-c', code]
    try:
        identifier = run(args).stdout.decode().strip()
        assert isolated.CONTAINER.fullmatch(identifier)
        assert isolated.docker(['start', '--attach', identifier]).stdout.decode().strip() == 'tmpfs limit passed'
    finally:
        isolated.terminate(name, label)
        (scratch / 'limit.cid').unlink(missing_ok=True)


def orphan_probe(source, key, scratch, image):
    name, label = 't4panel-verify-' + 'd' * 32, 'd' * 32
    args = isolated.arguments(BOT, OP, source, image, name, scratch / 'orphan.cid', label)
    try:
        identifier = run(args).stdout.decode().strip()
        assert isolated.CONTAINER.fullmatch(identifier)
        reject(lambda: isolated.verify(BOT, OP, source, key, scratch, image))
        assert isolated.docker(['inspect', identifier], check=False).returncode == 0
    finally:
        isolated.terminate(name, label)
        (scratch / 'orphan.cid').unlink(missing_ok=True)


def killed_launcher_probe(source, key, scratch, image):
    name, label = 't4panel-verify-' + 'e' * 32, 'e' * 32
    args = isolated.arguments(BOT, OP, source, image, name, scratch / 'killed.cid', label)
    index = args.index(image)
    args = args[:index] + ['--entrypoint', '/usr/bin/sleep', image, '30']
    pid = os.fork()
    if pid == 0:
        try:
            with isolated.global_slot():
                journal.create(isolated.GLOBAL_ROOT, label)
                identifier = run(args).stdout.decode().strip()
                isolated.docker(['start', identifier])
                os.kill(os.getpid(), signal.SIGKILL)
        except BaseException:
            os._exit(2)
        os._exit(3)
    _, status = os.waitpid(pid, 0)
    try:
        assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL
        assert journal.read(isolated.GLOBAL_ROOT) == label
        assert isolated.docker(['inspect', name], check=False).returncode == 0
        result = isolated.verify(BOT, OP, source, key, scratch, image)
        assert result['verified'] and journal.read(isolated.GLOBAL_ROOT) is None
        assert isolated.docker(['inspect', name], check=False).returncode != 0
    finally:
        isolated.terminate(name, label)
        (scratch / 'killed.cid').unlink(missing_ok=True)


def exercise(root, image):
    source, key, scratch = prepare_backup(root)
    entrypoint = json.loads(isolated.docker(['image', 'inspect', image]).stdout)[0]['Config']['Entrypoint']
    assert entrypoint[:4] == ['/usr/bin/timeout', '--signal=TERM', '--kill-after=10s', '600s']
    host_secret = root / 'host-secret'
    host_secret.write_text('not mounted')
    direct = subprocess.run([sys.executable, str(Path(__file__).with_name('verify-test-bot-backup.py')),
        BOT, OP, '--backup', str(source), '--key-file', str(key), '--scratch-root', str(scratch)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    assert direct.returncode != 0 and b'use the contained verifier' in direct.stderr
    sandbox_probe(source, key, scratch, image, host_secret)
    tmpfs_limit_probe(source, key, scratch, image)
    key_checks.exercise(BOT, OP, source, scratch, image)
    with isolated.global_slot():
        reject(lambda: isolated.verify(BOT, OP, source, key, scratch, image))
    orphan_probe(source, key, scratch, image)
    killed_launcher_probe(source, key, scratch, image)
    result = isolated.verify(BOT, OP, source, key, scratch, image)
    assert result['verified'] and result['containerIsolated'] and result['gitIntegrityVerified']
    assert result['baseTableCount'] == 1 and result['inboxQueued'] == 1 and result['databaseObjectsVerified']
    assert result['databaseRowsVerified']
    assert not result['telegramStateIncluded'] and not result['safeToActivate']
    assert KEY.decode() not in json.dumps(result)
    assert host_secret.read_text() == 'not mounted'
    assert [item.name for item in scratch.iterdir()] == ['.backup-capacity.lock']
    receipt = source / 'set.json'
    original_receipt = receipt.read_bytes()
    from t4panel_backup_inventory import summarize
    from t4panel_backup_rows import summarize as summarize_rows
    objects = summarize(b'baseTables\t6974656D73\n')
    wrong = {**objects, 'sha256': '0' * 64}
    options = {'defaults': {'characterSet': 'utf8mb4', 'collation': 'utf8mb4_unicode_ci'},
               'base_table_count': 1}
    try:
        receipt.write_bytes(backup_set.make(source, BOT, OP, KEY, 1700000000, **options,
                                           object_inventory=wrong, row_inventory=summarize_rows([('items', 1)])))
        reject(lambda: isolated.verify(BOT, OP, source, key, scratch, image))
        receipt.write_bytes(backup_set.make(source, BOT, OP, KEY, 1700000000, **options,
                                           object_inventory=objects, row_inventory=summarize_rows([('items', 2)])))
        reject(lambda: isolated.verify(BOT, OP, source, key, scratch, image))
        receipt.write_bytes(backup_set.make(source, BOT, OP, KEY, 1700000000, **options))
        assert 'databaseObjectsVerified' not in isolated.verify(BOT, OP, source, key, scratch, image)
    finally:
        receipt.write_bytes(original_receipt)
    journal_checks.exercise(source, key, scratch, image, BOT, OP, KEY, isolated)
    reject(lambda: isolated.verify(PEER, OP, source, key, scratch, image))
    reject(lambda: isolated.verify(BOT, OP, source, key, scratch, 'latest'))
    archive = source / 'backup' / 'backup.tar.gz'
    original = archive.read_bytes()
    archive.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    try:
        reject(lambda: isolated.verify(BOT, OP, source, key, scratch, image))
    finally:
        archive.write_bytes(original)
    with patch.object(isolated, 'TIMEOUT', 0):
        reject(lambda: isolated.verify(BOT, OP, source, key, scratch, image))
    assert [item.name for item in scratch.iterdir()] == ['.backup-capacity.lock']


if __name__ == '__main__':
    if os.geteuid() != 0 or len(sys.argv) != 2 or not isolated.IMAGE.fullmatch(sys.argv[1]):
        raise SystemExit('usage: sudo test-isolated-backup-verifier.py IMAGE_ID')
    with tempfile.TemporaryDirectory(prefix='t4panel-container-test-') as name:
        root = Path(name)
        global_root = root / 'global'
        global_root.mkdir(mode=0o700)
        with patch.object(isolated, 'GLOBAL_ROOT', global_root):
            exercise(root, sys.argv[1])
    print('isolated backup restore, scope, tampering, timeout and container boundary passed')
