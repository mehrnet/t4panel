#!/usr/bin/env python3
"""Interrupt a synthetic offline journal import without running cleanup."""
import importlib.util
import os
from pathlib import Path
import sys

SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-write-journal-transfer.py'))
fixture = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixture)


def main():
    if (len(sys.argv) != 4 or os.geteuid() != 0 or os.environ.get('GITHUB_ACTIONS') != 'true'
            or sys.argv[3] not in ('marker_linked', 'record_linked', 'marker_removed')):
        raise RuntimeError('requires an isolated root CI fixture')
    root, snapshot, target = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    def crash(stage):
        if stage == target:
            os._exit(73)
    fixture.apply(root, snapshot.read_bytes(), fault=crash)
    raise RuntimeError('requested interruption did not occur')


if __name__ == '__main__':
    main()
