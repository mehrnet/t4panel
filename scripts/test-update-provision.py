#!/usr/bin/env python3
"""Exercise the inbox provisioner without using any host service paths."""
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from t4panel_update_store import UpdateStore

BOT = '8863203143'
SPEC = importlib.util.spec_from_file_location('provision', Path(__file__).with_name('provision-update-inbox.py'))
PROVISION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROVISION)


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-provision-') as name:
        root = Path(name)
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(PROVISION, 'INBOX_ROOT', root), \
             patch('sys.argv', ['provision-update-inbox.py', BOT]), redirect_stdout(output), redirect_stderr(errors):
            assert PROVISION.main() == 0
            assert PROVISION.main() == 1
        assert 'provisioned' in output.getvalue() and 'failed' in errors.getvalue()
        store = UpdateStore(BOT, root, owner=os.getuid())
        try:
            assert store.stats()['total'] == 0
        finally:
            store.close()
    print('explicit inbox provisioning and existing-state refusal passed')


if __name__ == '__main__':
    run()
