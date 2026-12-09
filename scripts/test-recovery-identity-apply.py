#!/usr/bin/env python3
"""Exercise metadata application on a disposable, private recovery tree."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import t4panel_backup_restore as restore
import t4panel_recovery_identity_apply as apply
import t4panel_recovery_identity_map as identity

spec = importlib.util.spec_from_file_location('identity_map_fixture', Path(__file__).with_name('test-recovery-identity-map.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
BOT, OPERATION = fixture.BOT, 'a' * 32


def capability_checks():
    apply.require_capabilities()
    code = ('import sys; sys.path.insert(0, sys.argv[1]); '
            'from t4panel_recovery_identity_apply import require_capabilities; require_capabilities()')
    for capability in ('chown', 'dac_override', 'fowner'):
        result = subprocess.run(['setpriv', '--bounding-set=-' + capability, sys.executable, '-c', code,
                                 str(Path(__file__).parent)], capture_output=True, timeout=5)
        assert result.returncode != 0 and b'identity mapping requires CAP_CHOWN' in result.stderr


def stage(root):
    path = root / f'.mapping-recovery-{BOT}-{OPERATION}'
    path.mkdir(mode=0o700)
    restore.restore(root / 'backup.tar.gz', path / 'tree', BOT)
    return path


def access_checks(root, private, tree):
    for path in (root, private, private / 'tree'):
        path.chmod(0o711)
    try:
        file = tree / 'config.php'
        allowed = subprocess.run(['/usr/sbin/runuser', '-u', 'nobody', '--', 'cat', str(file)],
                                 capture_output=True, timeout=5)
        mapped = subprocess.run(['/usr/sbin/runuser', '-u', 'www-data', '--', 'cat', str(file)],
                                capture_output=True, timeout=5)
        denied = subprocess.run(['/usr/sbin/runuser', '-u', 'daemon', '--', 'cat', str(file)],
                                capture_output=True, timeout=5)
        assert allowed.returncode == 0 and allowed.stdout == b'fixture'
        assert mapped.returncode == 0 and mapped.stdout == b'fixture'
        assert denied.returncode != 0
    finally:
        private.chmod(0o700)
        (private / 'tree').chmod(0o700)
        root.chmod(0o700)


def exercise(root):
    _source, _config, manifest = fixture.fixture(root)
    document = fixture.map_document()
    private = stage(root)
    tree = private / 'tree' / 'tree'
    before = (tree / 'config.php').stat()
    bad = fixture.map_document()
    bad['users']['0'] = 0
    fixture.reject(lambda: apply.apply(private, BOT, OPERATION, manifest, bad))
    assert (tree / 'config.php').stat().st_uid == before.st_uid
    result = apply.apply(private, BOT, OPERATION, manifest, document)
    assert result['metadataApplied'] and not result['safeToActivate']
    expected = identity.plan(manifest, document)
    apply.verify_tree(tree, manifest, expected)
    access_checks(root, private, tree)
    (tree / 'config.php').write_text('tampered')
    fixture.reject(lambda: apply.verify_tree(tree, manifest, expected))
    fixture.reject(lambda: apply.apply(root, BOT, OPERATION, manifest, document))


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    capability_checks()
    with tempfile.TemporaryDirectory(prefix='t4-identity-apply-') as name:
        exercise(Path(name))
    print('private mapped recovery preserved ACLs and denied an unrelated user')


if __name__ == '__main__':
    main()
