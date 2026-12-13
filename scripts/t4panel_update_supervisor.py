#!/usr/bin/env python3
"""Bounded per-bot dispatcher supervisor candidate, without host integration."""
from concurrent.futures import ThreadPoolExecutor
import time

from t4panel_lifecycle import checked_bot
from t4panel_scheduler_roster import MAX_BOTS


class Supervisor:
    def __init__(self, bots, dispatch, *, concurrency=4, clock=time.monotonic):
        if (not isinstance(bots, (tuple, list)) or not bots or len(bots) > MAX_BOTS
                or len(set(bots)) != len(bots) or type(concurrency) is not int
                or not 1 <= concurrency <= 16):
            raise ValueError('invalid update worker roster')
        for bot in bots:
            checked_bot(bot)
        self.bots, self.dispatch, self.clock = tuple(bots), dispatch, clock
        self.concurrency = concurrency
        self.executor = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix='update')
        self.running, self.next_run, self.failures, self.status = {}, {}, {}, {}
        self.timing = {}
        self.pending_wakes = set()
        self.offset = 0
        self.closed = False

    def add(self, bots):
        if self.closed or not isinstance(bots, (tuple, list)):
            raise ValueError('invalid update supervisor addition')
        for bot in bots:
            checked_bot(bot)
        combined = tuple(dict.fromkeys((*self.bots, *bots)))
        if len(combined) > MAX_BOTS:
            raise ValueError('invalid update supervisor addition')
        self.bots = combined

    def wake(self, bot):
        if bot not in self.bots or self.closed:
            raise ValueError('unknown update supervisor bot')
        if bot in self.running:
            self.pending_wakes.add(bot)
            return
        if self.status.get(bot) in (None, 'idle', 'waiting'):
            self.next_run.pop(bot, None)

    def step(self):
        if self.closed:
            raise RuntimeError('update supervisor is closed')
        now = self.clock()
        for bot, future in list(self.running.items()):
            if not future.done():
                continue
            del self.running[bot]
            try:
                result = future.result()
                state = result.get('state')
            except Exception:
                state = 'unavailable'
            if state not in ('succeeded', 'idle', 'waiting', 'stopped', 'busy', 'retryable',
                             'configuration_error', 'uncertain', 'blocked_uncertain',
                             'blocked_inflight', 'lease_lost'):
                state = 'unavailable'
            self.status[bot] = state
            if state == 'succeeded' and isinstance(result.get('timing'), dict):
                timing = result['timing']
                if (set(timing) == {'durationMs', 'completedAt'}
                        and type(timing['durationMs']) is int and 0 <= timing['durationMs'] <= 3_600_000
                        and type(timing['completedAt']) is int and timing['completedAt'] >= 0):
                    self.timing[bot] = dict(timing)
            failures = self.failures.get(bot, 0) + 1 if state in (
                'retryable', 'configuration_error', 'unavailable', 'lease_lost') else 0
            self.failures[bot] = min(failures, 6)
            delay = min(60, 2 ** failures) if failures else (0 if state == 'succeeded' else 5)
            if bot in self.pending_wakes and state in ('idle', 'waiting'):
                delay = 0
            self.pending_wakes.discard(bot)
            self.next_run[bot] = now + delay
        ordered = self.bots[self.offset:] + self.bots[:self.offset]
        for bot in ordered:
            if len(self.running) >= self.concurrency:
                break
            if bot not in self.running and now >= self.next_run.get(bot, 0):
                self.running[bot] = self.executor.submit(self.dispatch, bot)
        self.offset = (self.offset + 1) % len(self.bots)
        return dict(self.status)

    def close(self):
        self.closed = True
        self.executor.shutdown(wait=True, cancel_futures=True)
