#!/usr/bin/env python3
"""Build and lint the test-pilot config replacement entirely in memory."""
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess

from t4panel_database_credential_record import load
import t4panel_pilot_php_config as config
from t4panel_pilot_php_render import render

SPEC = importlib.util.spec_from_file_location('prepared_pilot_check',
    Path(__file__).with_name('check-staged-pilot-credential.py'))
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)


def candidate(content, inspection, record, php, tokenizer=None):
    result = render(content, inspection, record)
    fields = config.tokenize(result, php, tokenizer)
    if any(fields[field]['value'] != inspection['fields'][field]['value'] for field in ('$dbhost', '$dbname')):
        raise ValueError('database identity changed')
    for field, key in (('$usernamedb', 'username'), ('$passworddb', 'password')):
        span = fields[field]
        value = result[span['start']:span['end']]
        if value[1:-1] != record[key].encode('ascii'):
            raise ValueError('rendered credential does not match')
    lint = subprocess.run([php, '-n', '-l'], input=result, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=5, check=False, cwd='/', env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    if lint.returncode:
        raise ValueError('rendered PHP configuration is invalid')
    return result


def preview(expected_agent, *, trees=CHECK.PREP.TREES, vault=CHECK.PREP.VAULT, php='/usr/bin/php', tokenizer=None):
    CHECK.check(expected_agent, 'runtime', trees=trees, vault=vault, php=php, tokenizer=tokenizer)
    pilot, initial = CHECK.PREP.inspect_pilot(expected_agent, trees, php, tokenizer)
    raw, tree, stamp = config.open_config(trees, pilot.owner)
    if (hashlib.sha256(raw).hexdigest(), tree, stamp) != (initial['sha256'], initial['tree'], initial['stamp']):
        raise ValueError('pilot configuration changed')
    protected = CHECK.PREP.ACCOUNT.vault_fd(vault)
    try:
        pinned = os.fstat(protected)
        record, initial_record = load(protected, config.BOT, 'runtime', pilot.binding)
        result = candidate(raw, initial, record, php, tokenizer)
        pilot.verify()
        current = Path(vault).lstat()
        if (current.st_dev, current.st_ino, current.st_uid, current.st_mode) != (
                pinned.st_dev, pinned.st_ino, pinned.st_uid, pinned.st_mode):
            raise ValueError('credential vault changed')
        again, final_record = load(protected, config.BOT, 'runtime', pilot.binding)
        if again != record or final_record != initial_record or config.inspect(trees, pilot.owner, php, tokenizer) != initial:
            raise ValueError('pilot preview inputs changed')
        CHECK.check(expected_agent, 'runtime', trees=trees, vault=vault, php=php, tokenizer=tokenizer)
        pilot.verify()
        return {'botId': config.BOT, 'previewReady': True, 'changesNeeded': result != raw,
                'phpSyntaxValid': True, 'syntaxCheckedBy': 'system-cli', 'runtimeChanged': False}
    finally:
        os.close(protected)
