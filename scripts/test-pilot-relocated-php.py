#!/usr/bin/env python3
"""Exercise relocated PHP tokenizer discovery on a disposable CI runner."""
import os
from pathlib import Path
import re
import stat

import t4panel_pilot_php_config as config
from t4panel_pilot_selected_php import cli_path, tokenizer_path, trusted_file
import test_pilot_relocated_php as fixture


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    candidates = sorted(Path('/usr/sbin').glob('php-fpm[0-9]*'))
    if not candidates:
        raise RuntimeError('fixture PHP-FPM missing')
    try:
        fpm = fixture.prepare(candidates[-1])
        cli, minor = cli_path(str(fpm))
        trusted_file(fpm)
        trusted_file(cli)
        extension, _stamp = tokenizer_path(cli, str(fpm), minor)
        assert extension and extension.startswith('/opt/t4panel/php/')
        opt_mode = stat.S_IMODE(fixture.PREFIX.parent.stat().st_mode)
        try:
            fixture.PREFIX.parent.chmod(opt_mode | 0o002)
            try:
                trusted_file(fpm)
                raise AssertionError('writable runtime ancestor was accepted')
            except ValueError:
                pass
        finally:
            fixture.PREFIX.parent.chmod(opt_mode)
        content = (b"<?php $dbhost='localhost'; $dbname='fixture'; "
                   b"$usernamedb='fixture'; $passworddb='fixture';")
        try:
            config.tokenize(content, str(cli))
            raise AssertionError('missing system tokenizer was accepted')
        except ValueError:
            pass
        result = config.tokenize(content, str(cli), extension)
        assert result['$dbname']['value'] == 'fixture' and re.fullmatch(r'8\.[0-6]|7\.4', minor)
        path = Path(extension)
        try:
            path.chmod(0o666)
            try:
                tokenizer_path(cli, str(fpm), minor)
                raise AssertionError('writable tokenizer was accepted')
            except ValueError:
                pass
        finally:
            path.chmod(0o644)
    finally:
        fixture.restore()
    print('relocated PHP tokenizer discovery, missing system module and tampering rejection passed')


if __name__ == '__main__':
    main()
