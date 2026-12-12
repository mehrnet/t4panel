#!/usr/bin/env python3
"""Check deterministic, bounded and non-disclosing backup object summaries."""
import copy
from unittest.mock import patch

import t4panel_backup_inventory as inventory
import t4panel_backup_rows as rows


def reject(action):
    try:
        action()
    except (ValueError, RuntimeError):
        return
    raise AssertionError('invalid database object inventory was accepted')


def main():
    samples = (b'views\t6974656D735F76696577\nbaseTables\t6974656D73\n'
               b'functions\tD8B3D984D8A7D985\n')
    summary = inventory.summarize(samples)
    assert inventory.summarize(b'\n'.join(reversed(samples.splitlines())) + b'\n') == summary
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
    counts = rows.summarize([('first', 3), ('دوم', 8)])
    assert counts == rows.summarize([('دوم', 8), ('first', 3)])
    assert counts['rows'] == 11 and counts['tables'] == 2 and 'first' not in repr(counts)
    assert rows.validate(counts, 2) == counts
    assert rows.summarize([('first', 4), ('دوم', 7)]) != counts
    assert rows.summarize([])['tables'] == 0 and rows.summarize([])['rows'] == 0
    for bad in ([('first', -1)], [('first', True)], [('first', 1), ('first', 2)],
                [('bad\0name', 1)], [('first', rows.MAX_COUNT + 1)], [('first',)], ['bad']):
        reject(lambda: rows.summarize(bad))
    reject(lambda: rows.validate({**counts, 'rows': True}, 2))
    reject(lambda: rows.validate(counts, 1))
    reject(lambda: rows.read(['/usr/bin/false'], "test'; DROP DATABASE other; --", []))
    print('database object summary ordering, validation and bounds passed')


if __name__ == '__main__':
    main()
