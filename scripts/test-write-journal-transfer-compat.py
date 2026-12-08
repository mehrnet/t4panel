#!/usr/bin/env python3
"""Demonstrate the incomplete-import marker across two agent versions."""
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


http = load('transfer_http', 'test-write-journal-transfer-http.py')
tracked, fixture = http.tracked, http.fixture


def check(binary, root, blocked):
    if blocked:
        http.blocked_start(binary, root, root / 'missing.sock')
        return
    process, log, _base = tracked.start(binary, root, root / 'missing.sock', [tracked.FIRST, tracked.PEER])
    try:
        process.terminate(); process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill(); process.wait(timeout=10)
        log.close()


def main():
    if (len(sys.argv) != 5 or any(value not in ('true', 'false') for value in sys.argv[3:])
            or os.geteuid() != 0 or os.environ.get('GITHUB_ACTIONS') != 'true'):
        raise RuntimeError('requires an isolated root CI runner and two agent binaries')
    with tempfile.TemporaryDirectory(prefix='t4-write-compat-', dir='/opt') as name:
        root = Path(name)
        root.chmod(0o755)
        old, new = root / 'old-agent', root / 'new-agent'
        for source, target in zip(sys.argv[1:3], (old, new)):
            shutil.copyfile(Path(source).resolve(), target)
            target.chmod(0o755)
        journal = fixture.journal(root / 'journal')
        (journal / '.import-pending').write_bytes(b'synthetic incomplete import')
        check(old, root, sys.argv[3] == 'true')
        check(new, root, sys.argv[4] == 'true')
    print('incomplete-import marker behavior matched both declared agent versions')


if __name__ == '__main__':
    main()
