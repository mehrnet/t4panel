#!/usr/bin/env python3
"""Exercise the fixed static-pilot config preview without executing PHP."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from unittest import mock
from test_static_pilot_snapshot import exercise as snapshot_exercise
from test_static_pilot_reconstruct import exercise as reconstruct_exercise

BOT = '8863203143'
SPEC = importlib.util.spec_from_file_location('pilot_fpm_fixture', Path(__file__).with_name('test-pilot-fpm-systemd.py'))
FPM = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FPM)
SPEC = importlib.util.spec_from_file_location('pilot_fpm_database',
    Path(__file__).with_name('probe-static-pilot-fpm-database.py'))
DATABASE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DATABASE)


def run(digest, *flags):
    helper = Path(__file__).with_name('preview-static-pilot-config.py')
    return subprocess.run([sys.executable, str(helper), *flags, digest], capture_output=True, text=True, timeout=40)


def selected_preview(digest, root):
    FPM.require_empty_runner(existing_tree=True, relocated=True)
    try:
        FPM.setup(root, existing_tree=True, relocated=True)
        assert FPM.RELOCATED.ORIGINAL is not None and not FPM.RELOCATED.ORIGINAL.exists()
        selected = FPM.SelectedPHP(FPM.IDENTITY.FpmIdentity())
        assert selected.tokenizer and selected.tokenizer.startswith('/opt/t4panel/php/')
        probe = subprocess.run([str(selected.path), '-n', '-d', 'extension=tokenizer', '-r',
                                'exit(function_exists("token_get_all") ? 0 : 1);'], capture_output=True)
        assert probe.returncode != 0
        result = run(digest, '--selected-runtime')
        assert result.returncode == 0 and not result.stderr
        data = json.loads(result.stdout)
        assert data['botId'] == BOT and data['previewReady'] and data['changesNeeded']
        assert data['phpSyntaxValid'] and data['syntaxCheckedBy'] == 'selected-php'
        assert not data['runtimeChanged'] and data['phpVersion'].startswith(('7.4.', '8.'))
        extension = Path(selected.tokenizer)
        try:
            extension.chmod(0o666)
            denied = run(digest, '--selected-runtime')
            assert denied.returncode != 0 and not denied.stdout
        finally:
            extension.chmod(0o644)
    finally:
        FPM.cleanup(existing_tree=True)


def database_probe(digest, root, vault):
    FPM.require_empty_runner(existing_tree=True)
    try:
        FPM.setup(root, existing_tree=True, mysql=True)
        helper = Path(__file__).with_name('probe-static-pilot-fpm-database.py')
        command = [sys.executable, str(helper), digest]
        result = subprocess.run(command, capture_output=True, text=True, timeout=40)
        assert result.returncode == 0 and not result.stderr
        data = json.loads(result.stdout)
        assert data['botId'] == BOT and data['connected'] and not data['runtimeChanged']
        assert not data['attachmentChecked'] and data['phpVersion'].startswith(('7.4.', '8.'))
        assert not list(FPM.RUNTIME.parent.glob('.t4panel-db-probe-*.php'))
        with mock.patch.object(DATABASE, 'same_mount', return_value=False):
            try:
                DATABASE.probe(digest)
                raise AssertionError('different database socket namespace was accepted')
            except ValueError:
                pass
        denied = subprocess.run(command[:-1] + ['0' * 64], capture_output=True, text=True, timeout=40)
        assert denied.returncode != 0 and not denied.stdout
        receipt = vault / f'{BOT}.runtime.ready'
        before = receipt.read_bytes()
        try:
            receipt.write_text('{}')
            denied = subprocess.run(command, capture_output=True, text=True, timeout=40)
            assert denied.returncode != 0 and not denied.stdout
        finally:
            receipt.write_bytes(before)
        assert not list(FPM.RUNTIME.parent.glob('.t4panel-db-probe-*.php'))
        token = snapshot_exercise(digest, Path('/t4panel') / BOT, vault)
    finally:
        FPM.cleanup(existing_tree=True)
    verifier = Path(__file__).with_name('verify-static-pilot-config-snapshot.py')
    checked = subprocess.run([sys.executable, str(verifier), token], capture_output=True, text=True, timeout=15)
    assert checked.returncode == 0 and json.loads(checked.stdout)['verified'] and not checked.stderr
    reconstruct_exercise(token, Path('/t4panel') / BOT, vault)


def exercise(digest, tree, vault, marker, root):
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
    selected_preview(digest, root)
    database_probe(digest, root, vault)
    assert not marker.exists() and config.read_bytes() == original
