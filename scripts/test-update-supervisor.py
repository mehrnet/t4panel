#!/usr/bin/env python3
"""Check worker capacity, bot isolation, backoff and shutdown without live services."""
from threading import Event
import time

from t4panel_update_supervisor import Supervisor

BOT, PEER = '8863203143', '8973044179'


def wait_for(predicate):
    deadline = time.monotonic() + 5
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError('supervisor fixture timed out')
        time.sleep(0.01)


def verify_wake_during_idle_scan():
    entered, release, repeated = Event(), Event(), Event()
    calls = []
    def work(bot):
        calls.append(bot)
        if len(calls) == 1:
            entered.set()
            if not release.wait(5):
                raise RuntimeError('fixture timed out')
            return {'state': 'idle'}
        repeated.set()
        return {'state': 'succeeded'}
    supervisor = Supervisor([BOT], work, clock=lambda: 100.0)
    try:
        supervisor.step()
        assert entered.wait(5)
        supervisor.wake(BOT)
        release.set()
        wait_for(lambda: supervisor.running[BOT].done())
        supervisor.step()
        assert repeated.wait(5), 'an update arriving during an idle scan lost its wake'
    finally:
        release.set()
        supervisor.close()


def verify_bot_timing():
    calls = {BOT: 0, PEER: 0}
    def work(bot):
        calls[bot] += 1
        return ({'state': 'succeeded', 'timing': {'durationMs': 12 if bot == BOT else 37, 'completedAt': 100}}
                if calls[bot] == 1 else {'state': 'idle'})
    supervisor = Supervisor([BOT, PEER], work, clock=lambda: 100.0)
    try:
        supervisor.step()
        wait_for(lambda: len(supervisor.running) == 2 and all(future.done() for future in supervisor.running.values()))
        supervisor.step()
        assert supervisor.timing[BOT] == {'durationMs': 12, 'completedAt': 100}
        assert supervisor.timing[PEER] == {'durationMs': 37, 'completedAt': 100}
    finally:
        supervisor.close()
    fresh = Supervisor([BOT], work)
    try:
        assert fresh.timing == {}
    finally:
        fresh.close()


def run():
    verify_wake_during_idle_scan()
    verify_bot_timing()
    entered, peer_entered, release = Event(), Event(), Event()
    clock = [100.0]
    calls = []
    def work(bot):
        calls.append(bot)
        if bot == BOT:
            entered.set()
            if not release.wait(5):
                raise RuntimeError('fixture timed out')
            return {'state': 'succeeded'}
        peer_entered.set()
        raise RuntimeError('secret failure must not appear in status')
    supervisor = Supervisor([BOT, PEER], work, concurrency=2, clock=lambda: clock[0])
    try:
        supervisor.step()
        assert entered.wait(5) and peer_entered.wait(5)
        wait_for(lambda: supervisor.running[PEER].done())
        assert supervisor.step()[PEER] == 'unavailable'
        assert calls.count(PEER) == 1 and calls.count(BOT) == 1
        clock[0] += 1
        supervisor.wake(PEER)
        supervisor.step()
        assert calls.count(PEER) == 1
        release.set()
        wait_for(lambda: supervisor.running[BOT].done())
        assert supervisor.step()[BOT] == 'succeeded'
    finally:
        release.set()
        supervisor.close()
    try:
        Supervisor(['7654321098'], work)
    except ValueError:
        pass
    else:
        raise AssertionError('unapproved bot admitted')
    print('bounded supervisor isolation, retry backoff and shutdown passed')


if __name__ == '__main__':
    run()
