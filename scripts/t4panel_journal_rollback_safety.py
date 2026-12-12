#!/usr/bin/env python3
"""Hold both test-bot fences while checking an offline journal for rollback."""
from contextlib import ExitStack, contextmanager
import os

from t4panel_held_flock import verify as held_lock
from t4panel_live_recovery import APPROVED, open_fence, verify_fence_root
from t4panel_mutation_fence_seal import verify as verify_seal
from t4panel_scheduler_control import control_lock
from t4panel_write_transfer_io import Journal, scan
from t4panel_write_transfer_services import require_stopped


def inspect(journal):
    journal.check_root()
    before = os.fstat(journal.directory)
    with scan(journal.directory) as entries:
        names = {entry.name for entry in entries}
    required = {'.initialized', '.agent.lock'}
    if not required.issubset(names):
        raise RuntimeError('journal identity is incomplete')
    for name in names - required:
        if not any(name.startswith(bot + '.') and name.endswith('.json') for bot in APPROVED):
            raise RuntimeError('unresolved or unrecognized journal state prevents rollback')
    counts = {bot: len(journal.records(bot)) for bot in sorted(APPROVED)}
    after = os.fstat(journal.directory)
    if (before.st_mtime_ns, before.st_ctime_ns) != (after.st_mtime_ns, after.st_ctime_ns):
        raise RuntimeError('journal changed during rollback inspection')
    journal.check_root()
    return counts


@contextmanager
def offline_scope(journal_root, owner, fences, control_root):
    """Keep the journal and cooperating test-bot mutations locked until exit.

    This does not switch the agent, hold a fence after exit or exclude a
    privileged operator bypassing the controls.
    """
    if os.geteuid() != 0 or type(owner) is not int or owner <= 0:
        raise PermissionError('journal rollback inspection requires root')
    with ExitStack() as stack:
        for bot in sorted(APPROVED):
            stack.enter_context(control_lock(bot, root=control_root))
        held = []
        for bot in sorted(APPROVED):
            directory, lock = open_fence(fences, bot)
            stack.callback(os.close, directory)
            stack.callback(os.close, lock)
            held.append((bot, directory, lock))
        require_stopped()
        journal = stack.enter_context(Journal(journal_root, owner))
        def verify():
            require_stopped()
            for bot, directory, lock in held:
                verify_fence_root(fences, directory)
                verify_seal(directory, bot, os.fstat(lock), 0)
                held_lock(lock)
            return inspect(journal)
        counts = verify()
        yield counts
        if verify() != counts:
            raise RuntimeError('journal changed while rollback inspection was held')
