#!/usr/bin/env python3
"""Probe one staged test-pilot panel account using a temporary read-only agent."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

from t4panel_database_credential_record import load
from t4panel_pilot_php_config import BOT, inspect
import t4panel_pilot_sidecar as sidecar

SPEC = importlib.util.spec_from_file_location('prepared_pilot_check',
    Path(__file__).with_name('check-staged-pilot-credential.py'))
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)


def runtime_units():
    result = {}
    for unit in ('t4panel-8863203143-php.service', 't4panel-8863203143-webhook.service'):
        result[unit] = subprocess.check_output(['/usr/bin/systemctl', 'show', unit, '--property=ActiveState',
                                                '--property=MainPID', '--property=InvocationID'], text=True, timeout=5)
    return result


def run(expected_agent, binary, digest, revision):
    CHECK.check(expected_agent, 'panel')
    pilot, initial = CHECK.PREP.inspect_pilot(expected_agent, CHECK.PREP.TREES, '/usr/bin/php')
    vault = CHECK.PREP.ACCOUNT.vault_fd(CHECK.PREP.VAULT)
    previous = sidecar.live_binding
    try:
        record, initial_record = load(vault, BOT, 'panel', pilot.binding)
        def prepared_binding(pid):
            if pid != pilot.pid:
                raise RuntimeError('source agent changed')
            pilot.verify()
            return [record[key] for key in ('socket', 'database', 'username', 'password')]
        sidecar.live_binding = prepared_binding
        before = runtime_units()
        checks = sidecar.run(binary, digest, revision)
        checks['testRuntimeProcessesUnchanged'] = before == runtime_units()
        if not checks['testRuntimeProcessesUnchanged']:
            raise RuntimeError('test-bot runtime processes changed')
        pilot.verify()
        if inspect(CHECK.PREP.TREES, pilot.owner) != initial:
            raise RuntimeError('pilot configuration changed')
        current, current_record = load(vault, BOT, 'panel', pilot.binding)
        if current != record or current_record != initial_record:
            raise RuntimeError('prepared credential changed')
        CHECK.check(expected_agent, 'panel')
        return {'botId': BOT, 'temporary': True, 'preparedPanelCredential': True,
                'attachedToLiveAgent': False, 'checks': checks}
    finally:
        sidecar.live_binding = previous
        os.close(vault)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('expected_agent_sha256')
    parser.add_argument('candidate_binary')
    parser.add_argument('candidate_sha256')
    parser.add_argument('candidate_revision')
    args = parser.parse_args()
    try:
        result = run(args.expected_agent_sha256, args.candidate_binary,
                     args.candidate_sha256, args.candidate_revision)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception:
        print('prepared pilot sidecar verification failed', file=sys.stderr)
        return 1


if __name__ == '__main__':
    signal.signal(signal.SIGHUP, sidecar.interrupted)
    signal.signal(signal.SIGTERM, sidecar.interrupted)
    raise SystemExit(main())
