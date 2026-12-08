#!/usr/bin/env python3
"""Exercise the fixed static-pilot config preview without executing PHP."""
import json
from pathlib import Path
import subprocess
import sys

BOT = '8863203143'


def run(digest):
    helper = Path(__file__).with_name('preview-static-pilot-config.py')
    return subprocess.run([sys.executable, str(helper), digest], capture_output=True, text=True, timeout=40)


def exercise(digest, tree, vault, marker):
    config = tree / 'config.php'
    original = config.read_bytes()
    result = run(digest)
    assert result.returncode == 0 and not result.stderr
    assert json.loads(result.stdout) == {'botId': BOT, 'previewReady': True, 'changesNeeded': True,
                                         'phpSyntaxValid': True, 'syntaxCheckedBy': 'system-cli',
                                         'runtimeChanged': False}
    assert config.read_bytes() == original and not marker.exists()
    denied = run('0' * 64)
    assert denied.returncode != 0 and not denied.stdout
    receipt = vault / f'{BOT}.runtime.ready'
    before = receipt.read_bytes()
    try:
        receipt.write_text('{}')
        denied = run(digest)
        assert denied.returncode != 0 and not denied.stdout
    finally:
        receipt.write_bytes(before)
    try:
        config.write_bytes(original + b'\nif (\n')
        denied = run(digest)
        assert denied.returncode != 0 and not denied.stdout
    finally:
        config.write_bytes(original)
    assert not marker.exists() and config.read_bytes() == original
