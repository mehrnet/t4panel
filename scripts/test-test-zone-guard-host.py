#!/usr/bin/env python3
"""Check test-zone upgrade scope and retained-state comparisons."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import t4panel_test_guard_upgrade_host as pilot


def denied(callback):
    try:
        callback()
    except RuntimeError:
        return
    raise AssertionError('unsafe test-zone upgrade was accepted')


def main():
    bots = ('8863203143', '8973044179')
    with tempfile.TemporaryDirectory(prefix='t4-guard-host-') as name:
        root = Path(name)
        trees = root / 'trees'; trees.mkdir()
        for bot in bots:
            (trees / bot).mkdir()
        registry, roster, mapping = root / 'registry.json', root / 'roster.json', root / 'mapping.json'
        registry.write_text(json.dumps({'bindings': [{'botId': bot} for bot in bots]}))
        roster.write_text(json.dumps({'botIds': list(bots)}))
        mapping.write_text(json.dumps({'bots': {bot: 't4b' + bot for bot in bots}}))
        guard = SimpleNamespace(BOT_IDS=bots, TREES=trees)
        active = {'scheduler', 'router', 'control'}
        shared = SimpleNamespace(REGISTRY=registry, SERVICES=('scheduler', 'router'), SOCKETS=('control',),
                                 unit_active=lambda unit: unit in active)
        prior = SimpleNamespace(ROSTER=roster, process_digest=lambda unit: pilot.SCHEDULER if unit == 't4panel-scheduler.service' else pilot.OLD,
                                command=lambda *_args: SimpleNamespace(stdout=b'no\n'), verify_shared=lambda _pids: None)
        old = SimpleNamespace(previous=prior, p=shared)
        module = SimpleNamespace(Driver=lambda: old, guard=guard)
        with patch.object(pilot.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=65534)):
            host = pilot.Host(module, None, None, root / 'policy', mapping=mapping)
        host.check()
        (trees / '1234567890').mkdir()
        denied(host.check)
        (trees / '1234567890').rmdir()
        active.remove('control')
        denied(host.check)
        host.check_recovery()
        active.add('control')
        before = {'grants': {}, 'journal': {'first': 1}, 'cutoffs': {bot: (1, 2) for bot in bots}, 'pids': {}}
        with patch.object(host, 'snapshot', return_value={**before, 'journal': {'first': 2}}):
            denied(lambda: host.compare(before, pilot.NEW))
        with patch.object(host, 'snapshot', return_value={**before, 'cutoffs': {bot: (0, 2) for bot in bots}}):
            denied(lambda: host.compare(before, pilot.NEW))
        with patch.object(host, 'snapshot', return_value=before):
            host.compare(before, pilot.NEW)
    print('test-zone scope and retained-state checks rejected unsafe changes')


if __name__ == '__main__':
    main()
