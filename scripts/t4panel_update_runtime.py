#!/usr/bin/env python3
"""Explicitly started update runtime candidate for approved test bots."""
import argparse
import importlib.util
import os
from pathlib import Path
from queue import Empty, Full, Queue
import signal
import sqlite3
import sys
from threading import Event, Thread
import time

from t4panel_lifecycle import Manager, Readiness, checked_bot
from t4panel_update_config import load
from t4panel_update_server import Server
from t4panel_update_store import InboxError, UpdateStore
from t4panel_update_status import publish
from t4panel_update_supervisor import Supervisor
from t4panel_update_roster import read as read_roster
from t4panel_update_worker import run_one

SETTINGS = Path('/etc/t4panel-updates')
WEBHOOKS = Path('/etc/t4panel-webhooks')
INBOX = Path('/var/lib/t4panel-updates')


class Runtime:
    def __init__(self, bots, port, manager, *, settings, webhooks, inbox, trees, sockets,
                 deliver=None, concurrency=4, status_root=None, roster_path=None, roster_interval=2):
        if not isinstance(bots, (tuple, list)) or not bots or len(set(bots)) != len(bots):
            raise ValueError('invalid update runtime roster')
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('invalid update runtime port')
        if type(roster_interval) not in (int, float) or not .1 <= roster_interval <= 60:
            raise ValueError('invalid update roster interval')
        self.bots, self.manager = tuple(bots), manager
        self.settings, self.webhooks, self.inbox = settings, webhooks, inbox
        self.trees, self.sockets, self.deliver, self.port = trees, sockets, deliver, port
        for bot in bots:
            self.validate_bot(bot)
        self.status_root = status_root
        self.roster_path, self.roster_interval = roster_path, roster_interval
        self.notifications = Queue(maxsize=256)
        self.server = Server(('127.0.0.1', port), webhooks, inbox,
                             owner=manager.root_uid, bots=set(bots), on_accepted=self.notify)
        self.supervisor = Supervisor(bots, self.dispatch, concurrency=concurrency)

    def validate_bot(self, bot):
        checked_bot(bot)
        load(bot, root=self.settings, webhook_root=self.webhooks, port=self.port, owner=self.manager.root_uid)
        store = UpdateStore(bot, self.inbox, owner=self.manager.root_uid)
        store.close()

    def refresh_roster(self):
        desired = read_roster(self.roster_path, owner=self.manager.root_uid)
        if not set(self.bots) <= set(desired):
            raise ValueError('removing a running update bot requires a controlled restart')
        additions = tuple(bot for bot in desired if bot not in self.bots)
        for bot in additions:
            self.validate_bot(bot)
        if additions:
            self.supervisor.add(additions)
            self.bots += additions
            self.server.add_bots(additions)

    def notify(self, bot):
        try:
            self.notifications.put_nowait(bot)
        except Full:
            pass

    def dispatch(self, bot):
        kwargs = {'deliver': self.deliver} if self.deliver is not None else {}
        started = time.monotonic_ns()
        result = run_one(bot, self.manager, settings_root=self.settings, webhook_root=self.webhooks,
                         inbox_root=self.inbox, port=self.port, tree_root=self.trees,
                         socket_root=self.sockets, **kwargs)
        if result.get('state') == 'succeeded':
            elapsed = (time.monotonic_ns() - started) // 1_000_000
            if 0 <= elapsed <= 3_600_000:
                result['timing'] = {'durationMs': elapsed, 'completedAt': int(time.time())}
        return result

    def run(self, stop):
        receiver = Thread(target=self.server.serve_forever, daemon=True)
        receiver.start()
        last_report, next_roster, roster_error = 0.0, 0.0, False
        try:
            while not stop.wait(0.25):
                if not receiver.is_alive():
                    raise RuntimeError('local update receiver stopped unexpectedly')
                now = time.monotonic()
                if self.roster_path is not None and now >= next_roster:
                    try:
                        self.refresh_roster()
                        if roster_error:
                            print('update roster recovered', file=sys.stderr, flush=True)
                        roster_error = False
                    except (OSError, ValueError, RuntimeError, sqlite3.Error):
                        if not roster_error:
                            print('update roster rejected; existing bots remain active', file=sys.stderr, flush=True)
                        roster_error = True
                    next_roster = now + self.roster_interval
                while True:
                    try:
                        self.supervisor.wake(self.notifications.get_nowait())
                    except Empty:
                        break
                self.supervisor.step()
                if self.status_root is not None and time.monotonic() - last_report >= 5:
                    for bot in self.bots:
                        future = self.supervisor.running.get(bot)
                        state = ('running' if future is not None and not future.done()
                                 else self.supervisor.status.get(bot, 'starting'))
                        try:
                            publish(self.status_root, bot, state, owner=self.manager.root_uid,
                                    timing=self.supervisor.timing.get(bot))
                        except (OSError, TypeError, ValueError, InboxError):
                            pass
                    last_report = time.monotonic()
        finally:
            self.server.shutdown()
            receiver.join()
            self.server.server_close()
            self.supervisor.close()
            if self.status_root is not None:
                for bot in self.bots:
                    try:
                        publish(self.status_root, bot, 'offline', owner=self.manager.root_uid)
                    except (OSError, ValueError, InboxError):
                        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    roster = parser.add_mutually_exclusive_group(required=True)
    roster.add_argument('--bot', action='append')
    roster.add_argument('--roster')
    parser.add_argument('--port', type=int, required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('the update runtime requires root')
    path = Path(__file__).with_name('public-router-readiness.py')
    spec = importlib.util.spec_from_file_location('t4panel_update_readiness', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = module.load_inventory().checked_config(module.CONFIG)
    manager = Manager(Readiness(module, config))
    bots = read_roster(args.roster) if args.roster else args.bot
    runtime = Runtime(bots, args.port, manager, settings=SETTINGS, webhooks=WEBHOOKS,
                      inbox=INBOX, trees=Path('/t4panel'), sockets=Path('/run'),
                      status_root=Path('/run/t4panel-updates'), roster_path=args.roster)
    stop = Event()
    signal.signal(signal.SIGTERM, lambda _signum, _frame: stop.set())
    signal.signal(signal.SIGINT, lambda _signum, _frame: stop.set())
    runtime.run(stop)


if __name__ == '__main__':
    main()
