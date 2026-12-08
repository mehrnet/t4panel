#!/usr/bin/env python3
"""Verify protected pilot credential records using disposable MariaDB."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

BOT = '8863203143'


def run(digest, purpose):
    helper = Path(__file__).with_name('check-staged-pilot-credential.py')
    return subprocess.run([sys.executable, str(helper), '--purpose', purpose, digest],
                          capture_output=True, text=True, timeout=30)


def rejected(digest, purpose):
    result = run(digest, purpose)
    assert result.returncode != 0 and not result.stdout
    assert result.stderr == 'prepared pilot credential could not be verified\n'


def succeeded(digest, purpose):
    result = run(digest, purpose)
    assert result.returncode == 0 and not result.stderr
    assert json.loads(result.stdout) == {'botId': BOT, 'purpose': purpose, 'verified': True,
                                         'attachmentChecked': False, 'runtimeChanged': False}


def record_tampering(digest, vault):
    record = vault / f'{BOT}.runtime.json'
    receipt = vault / f'{BOT}.runtime.ready'
    before_record, before_receipt = record.read_bytes(), receipt.read_bytes()
    try:
        record.chmod(0o644)
        rejected(digest, 'runtime')
        record.chmod(0o600)
        receipt.write_bytes(b'{"schema":1,"schema":1,"credentialSha256":"bad"}\n')
        rejected(digest, 'runtime')
        receipt.write_bytes(before_receipt)
        altered = json.loads(before_record)
        altered['database'] = 'another_schema'
        raw = (json.dumps(altered, separators=(',', ':')) + '\n').encode()
        record.write_bytes(raw)
        receipt.write_text(json.dumps({'schema': 1, 'credentialSha256': hashlib.sha256(raw).hexdigest()}))
        rejected(digest, 'runtime')
        record.write_bytes(before_record)
        receipt.write_bytes(before_receipt)
        real = vault / 'real-runtime.json'
        record.rename(real)
        record.symlink_to(real.name)
        try:
            rejected(digest, 'runtime')
        finally:
            record.unlink()
            real.rename(record)
    finally:
        record.write_bytes(before_record)
        record.chmod(0o600)
        receipt.write_bytes(before_receipt)
    succeeded(digest, 'runtime')


def account_grants(digest, vault, socket, sql):
    record = json.loads((vault / f'{BOT}.runtime.json').read_bytes())
    user = record['username']
    sql.command(socket, f"REVOKE ALL PRIVILEGES ON `fence\\_test`.* FROM '{user}'@'localhost'")
    rejected(digest, 'runtime')
    sql.command(socket, f"GRANT ALL PRIVILEGES ON `fence\\_test`.* TO '{user}'@'localhost'")
    succeeded(digest, 'runtime')
    succeeded(digest, 'panel')


def exercise(digest, vault, socket, sql):
    succeeded(digest, 'runtime')
    succeeded(digest, 'panel')
    rejected('0' * 64, 'panel')
    record_tampering(digest, vault)
    account_grants(digest, vault, socket, sql)
