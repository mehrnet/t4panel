#!/usr/bin/env python3
"""Exit abruptly at an offline recovery-set publication boundary in CI."""
import os
from pathlib import Path
import sys

import t4panel_recovery_pair_tls as transport


def main():
    if len(sys.argv) != 6 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and fixture inputs')
    root = Path(sys.argv[1])
    final = root / sys.argv[2]
    receipt, snapshot, target = Path(sys.argv[3]).read_bytes(), Path(sys.argv[4]).read_bytes(), sys.argv[5]
    def interrupt(stage):
        if stage == target:
            os._exit(73)
    transport.publish(root, final, receipt, snapshot, fault=interrupt)
    raise AssertionError('publication did not reach the interruption point')


if __name__ == '__main__':
    main()
