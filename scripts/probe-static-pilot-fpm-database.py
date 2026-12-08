#!/usr/bin/env python3
"""Check the prepared test-pilot database account through its FPM pool."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

from t4panel_database_credential_record import load
from t4panel_pilot_fpm_identity import FpmIdentity, RUNTIME
from t4panel_pilot_php_config import BOT, inspect
from t4panel_pilot_php_preview import CHECK
from t4panel_pilot_selected_php import SelectedPHP, same_mount
import t4panel_pilot_fpm_database as fpm


def probe(expected_agent):
    if not re.fullmatch(r'[0-9a-f]{64}', expected_agent):
        raise ValueError('invalid agent digest')
    identity = FpmIdentity()
    selected = SelectedPHP(identity)
    php, tokenizer = str(selected.path), selected.tokenizer
    CHECK.check(expected_agent, 'runtime', php=php, tokenizer=tokenizer)
    pilot, initial = CHECK.PREP.inspect_pilot(expected_agent, CHECK.PREP.TREES, php, tokenizer)
    vault = CHECK.PREP.ACCOUNT.vault_fd(CHECK.PREP.VAULT)
    try:
        pinned = os.fstat(vault)
        record, stamp = load(vault, BOT, 'runtime', pilot.binding)
        socket = CHECK.PREP.ACCOUNT.database_socket(pilot.binding)
        socket_initial = socket.lstat()

        def verify():
            selected.verify()
            pilot.verify()
            current_socket = socket.lstat()
            if ((current_socket.st_dev, current_socket.st_ino) != (socket_initial.st_dev, socket_initial.st_ino)
                    or not same_mount(identity.pid, socket)):
                raise ValueError('FPM database socket changed')
            if inspect(CHECK.PREP.TREES, pilot.owner, php, tokenizer) != initial:
                raise ValueError('pilot configuration changed')
            current = Path(CHECK.PREP.VAULT).lstat()
            if (current.st_dev, current.st_ino, current.st_uid, current.st_mode) != (
                    pinned.st_dev, pinned.st_ino, pinned.st_uid, pinned.st_mode):
                raise ValueError('credential vault changed')
            again, new_stamp = load(vault, BOT, 'runtime', pilot.binding)
            if again != record or new_stamp != stamp:
                raise ValueError('credential record changed')

        def verify_script(path):
            if not same_mount(identity.pid, path):
                raise ValueError('FPM probe file differs from host')

        result = fpm.probe(RUNTIME, CHECK.PREP.TREES / BOT / 'config.php', identity.uid, identity.gid,
                           record, verify, verify_script)
        CHECK.check(expected_agent, 'runtime', php=php, tokenizer=tokenizer)
        verify()
        result.update({'phpVersion': selected.version, 'attachmentChecked': False})
        return result
    finally:
        os.close(vault)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('expected_agent_sha256')
    args = parser.parse_args()
    try:
        print(json.dumps(probe(args.expected_agent_sha256), separators=(',', ':')))
        return 0
    except Exception:
        print('test-bot FPM credential probe failed', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
