#!/usr/bin/env python3
"""Exercise the fixed-path static pilot CLI in an isolated CI environment."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from test_static_pilot_record import exercise
from test_static_pilot_sidecar import exercise as sidecar_exercise
from test_static_pilot_preview import exercise as preview_exercise

BOT = '8863203143'


def command_preflight(digest, root, socket_path, sql, write_config, config_fixture, binary):
    trees = Path('/t4panel')
    vault = Path('/var/lib/t4panel-database-credentials')
    if os.path.lexists(trees) or os.path.lexists(vault):
        raise RuntimeError('refusing to replace an existing pilot tree or credential vault')
    trees.mkdir(mode=0o755)
    try:
        before_users = sql.command(socket_path, 'SELECT COUNT(*) FROM mysql.user')
        tree = trees / BOT
        tree.mkdir(mode=0o770)
        write_config(tree, config_fixture(tree, root / 'cli-unexpected-execution'))
        command = [sys.executable, str(Path(__file__).with_name('prepare-static-pilot-database-account.py')),
                   '--check', digest]
        response = subprocess.run(command, capture_output=True, text=True, timeout=15, check=True)
        assert json.loads(response.stdout) == {'botId': BOT, 'staticPilot': True,
                                                'databaseMatched': True, 'runtimeChanged': False}
        assert not response.stderr and not (root / 'cli-unexpected-execution').exists()
        failed = subprocess.run(command[:-1] + ['0' * 64], capture_output=True, text=True, timeout=15)
        assert failed.returncode != 0 and not failed.stdout
        assert not vault.exists()
        assert sql.command(socket_path, 'SELECT COUNT(*) FROM mysql.user') == before_users
        created = subprocess.run(command[:2] + ['--purpose', 'panel', digest], capture_output=True,
                                 text=True, timeout=30, check=True)
        assert json.loads(created.stdout) == {'botId': BOT, 'purpose': 'panel', 'created': True,
                                              'attached': False, 'staticPilot': True, 'runtimeChanged': False}
        assert not created.stderr and (vault / f'{BOT}.panel.ready').is_file()
        assert sql.command(socket_path, 'SELECT COUNT(*) FROM mysql.user') == [str(int(before_users[0]) + 1)]
        created = subprocess.run(command[:2] + ['--purpose', 'runtime', digest], capture_output=True,
                                 text=True, timeout=30, check=True)
        assert json.loads(created.stdout) == {'botId': BOT, 'purpose': 'runtime', 'created': True,
                                              'attached': False, 'staticPilot': True, 'runtimeChanged': False}
        assert sql.command(socket_path, 'SELECT COUNT(*) FROM mysql.user') == [str(int(before_users[0]) + 2)]
        exercise(digest, vault, socket_path, sql)
        preview_exercise(digest, tree, vault, root / 'cli-unexpected-execution', root)
        revision = os.getenv('T4PANEL_TEST_REVISION')
        if revision:
            sidecar_exercise(digest, binary, revision, vault)
    finally:
        shutil.rmtree(trees)
        if vault.exists():
            shutil.rmtree(vault)
