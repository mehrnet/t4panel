#!/usr/bin/env python3
"""Exercise the fixed prepared-credential sidecar CLI on disposable services."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

BOT = '8863203143'


def command(source_digest, binary, digest, revision):
    helper = Path(__file__).with_name('check-prepared-panel-sidecar.py')
    return subprocess.run([sys.executable, str(helper), source_digest, str(binary), digest, revision],
                          capture_output=True, text=True, timeout=40)


def exercise(source_digest, original, revision, vault):
    with tempfile.TemporaryDirectory(prefix='t4-sidecar-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(original, binary)
        binary.chmod(0o755)
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        for expected, candidate, commit in (('0' * 64, digest, revision),
                                             (source_digest, '0' * 64, revision),
                                             (source_digest, digest, 'wrong-revision')):
            result = command(expected, binary, candidate, commit)
            assert result.returncode != 0 and not result.stdout
            assert result.stderr == 'prepared pilot sidecar verification failed\n'
        receipt = vault / f'{BOT}.panel.ready'
        original_receipt = receipt.read_bytes()
        try:
            receipt.write_text('{}')
            result = command(source_digest, binary, digest, revision)
            assert result.returncode != 0 and not result.stdout
        finally:
            receipt.write_bytes(original_receipt)
        result = command(source_digest, binary, digest, revision)
        assert result.returncode == 0 and not result.stderr
        output = json.loads(result.stdout)
        assert output['botId'] == BOT and output['temporary'] and output['preparedPanelCredential']
        assert not output['attachedToLiveAgent'] and all(output['checks'].values())
        record = json.loads((vault / f'{BOT}.panel.json').read_bytes())
        assert record['password'] not in result.stdout and record['username'] not in result.stdout
