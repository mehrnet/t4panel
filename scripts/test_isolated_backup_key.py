#!/usr/bin/env python3
"""Exercise missing and oversized stdin keys in the packaged container."""
import subprocess

import t4panel_isolated_restore as isolated


def exercise(bot, operation, source, scratch, image):
    cases = (b'', b'synthetic-sensitive', b'x' * 4097)
    for index, secret in enumerate(cases):
        label = str(index + 1) * 32
        name = 't4panel-verify-' + label
        cid = scratch / ('bad-key-' + str(index) + '.cid')
        args = isolated.arguments(bot, operation, source, image, name, cid, label)
        try:
            created = subprocess.run(args, env=isolated.ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, timeout=30, check=True).stdout.decode().strip()
            assert isolated.CONTAINER.fullmatch(created)
            result = subprocess.run(isolated.DOCKER + ['start', '--attach', '--interactive', created],
                                    env=isolated.ENV, input=secret, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, timeout=30, check=False)
            assert result.returncode != 0 and b'invalid backup authentication key' in result.stdout
            if secret:
                assert secret not in result.stdout
        finally:
            isolated.terminate(name, label)
            cid.unlink(missing_ok=True)
