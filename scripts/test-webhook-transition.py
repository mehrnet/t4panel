#!/usr/bin/env python3
"""Check transition decisions for restart and conflicting owners."""
from t4panel_webhook_transition import decide


def run():
    for action, expected, desired in (('attach', 'absent', 'matching'),
                                      ('withdraw', 'matching', 'absent')):
        assert decide(action, 'prepared', expected) == 'persist_intent'
        assert decide(action, 'prepared', desired) == 'verify_existing'
        assert decide(action, 'prepared', 'other') == 'operator_required'
        for state in ('matching', 'absent', 'other'):
            assert decide(action, 'mutating', state) == 'reconcile_unknown'
            assert decide(action, 'conflict', state) == 'operator_required'
        assert decide(action, 'confirmed', desired) == 'complete'
        assert decide(action, 'confirmed', expected) == 'operator_required'
    for args in (('bad', 'prepared', 'absent'), ('attach', 'bad', 'absent'),
                 ('attach', 'prepared', 'bad')):
        try:
            decide(*args)
        except ValueError:
            continue
        raise AssertionError('invalid transition state was accepted')
    print('webhook transition decisions fail closed on unknown outcomes')


if __name__ == '__main__':
    run()
