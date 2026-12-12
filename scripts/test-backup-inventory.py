#!/usr/bin/env python3
"""Check deterministic, bounded and non-disclosing backup object summaries."""
import copy
from unittest.mock import patch

import t4panel_backup_inventory as inventory


def reject(action):
    try:
        action()
    except (ValueError, RuntimeError):
        return
    raise AssertionError('invalid database object inventory was accepted')


def main():
    rows = (b'views\t6974656D735F76696577\nbaseTables\t6974656D73\n'
            b'functions\tD8B3D984D8A7D985\n')
    summary = inventory.summarize(rows)
    assert inventory.summarize(b'\n'.join(reversed(rows.splitlines())) + b'\n') == summary
    assert summary['counts']['baseTables'] == 1 and summary['counts']['views'] == 1
    assert summary['counts']['functions'] == 1 and 'items' not in repr(summary)
    assert inventory.validate(summary, 1) == summary
    for bad in (b'views\t\n', b'views\t00\n', b'views\tff\n', b'unknown\t61\n',
                b'views\t61\nviews\t61\n', b'views\tGG\n', b'views\tFF\n', b'unsupported\t61\n',
                b'views\t' + b'41' * 257 + b'\n'):
        reject(lambda: inventory.summarize(bad))
    for change in ({'sha256': 'x' * 64}, {'sha256': '0' * 63}, {'counts': {'baseTables': 1}},
                   {'counts': {**summary['counts'], 'views': True}}, {'extra': 1}):
        invalid = copy.deepcopy(summary)
        invalid.update(change)
        reject(lambda: inventory.validate(invalid, 1))
    reject(lambda: inventory.validate(summary, 2))
    with patch.object(inventory, 'MAX_OBJECTS', 1):
        reject(lambda: inventory.summarize(b'views\t61\nviews\t62\n'))
    reject(lambda: inventory.read(['/usr/bin/false'], "test'; DROP DATABASE other; --"))
    print('database object summary ordering, validation and bounds passed')


if __name__ == '__main__':
    main()
