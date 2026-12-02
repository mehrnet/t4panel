#!/usr/bin/env python3
"""Pure decisions for a durable webhook transition; no network or disk access."""

PHASES = {'prepared', 'mutating', 'confirmed', 'conflict'}
ACTIONS = {'attach', 'withdraw'}
STATES = {'matching', 'absent', 'other'}


def decide(action, phase, observed):
    """Return the next safe action without repeating an uncertain mutation.

    This is only a decision primitive: callers must serialize each bot, persist
    the mutating intent before invoking the API, pin configuration, and verify
    lifecycle fencing. A matching URL does not prove delivery or settings.
    """
    if action not in ACTIONS or phase not in PHASES or observed not in STATES:
        raise ValueError('invalid webhook transition state')
    desired = 'matching' if action == 'attach' else 'absent'
    expected = 'absent' if action == 'attach' else 'matching'
    if phase == 'conflict':
        return 'operator_required'
    if phase == 'confirmed':
        return 'complete' if observed == desired else 'operator_required'
    if phase == 'prepared':
        if observed == desired:
            return 'verify_existing'
        return 'persist_intent' if observed == expected else 'operator_required'
    # The request may still complete after a timeout. Even if the desired URL
    # is observed, a caller must confirm the remote operation has quiesced.
    return 'reconcile_unknown'
