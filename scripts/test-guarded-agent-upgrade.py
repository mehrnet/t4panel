#!/usr/bin/env python3
"""Check failure ordering for the guarded shared-agent switch."""
from contextlib import contextmanager

from t4panel_guarded_agent_upgrade import switch


class Driver:
    def __init__(self, fail=None, unsafe=False):
        self.fail, self.unsafe, self.events = fail, unsafe, []

    def step(self, name):
        self.events.append(name)
        if self.fail == name:
            self.fail = None
            raise RuntimeError('injected')

    def check(self): self.step('check')
    def observe(self): self.step('observe'); return 'state'
    def verify_baseline(self, before): assert before == 'state'; self.step('baseline')
    def verify_candidate(self, before): assert before == 'state'; self.step('candidate')
    def record(self, phase): self.step('record:' + phase)
    def stop(self): self.step('stop')
    def install(self): self.step('install')
    def reload(self): self.step('reload')
    def start_baseline(self): self.step('start-baseline')
    def start_candidate(self): self.step('start-candidate')

    def restore(self):
        self.step('restore')
        if self.unsafe:
            raise RuntimeError('journal changed')

    @contextmanager
    def hold(self):
        self.step('hold')
        try:
            yield
        finally:
            self.events.append('release')

    @contextmanager
    def offline(self):
        self.step('offline')
        try:
            yield
        finally:
            self.events.append('offline-exit')


def main():
    driver = Driver()
    assert switch(driver, check_only=True) == {'checked': True, 'activated': False}
    assert 'stop' not in driver.events and not any(item.startswith('record:') for item in driver.events)
    driver = Driver()
    assert switch(driver) == {'checked': True, 'activated': True}
    assert driver.events[-2:] == ['record:verified', 'release']
    for phase in ('stop', 'record:stopped', 'offline', 'install', 'record:configured',
                  'reload', 'start-candidate', 'candidate', 'record:verified'):
        driver = Driver(fail=phase)
        try:
            switch(driver)
        except RuntimeError as error:
            assert str(error) == 'injected'
        else:
            raise AssertionError('failed guarded switch was accepted')
        assert driver.events[-2:] == ['record:baseline_restored', 'release']
        assert driver.events.count('restore') == 1
    driver = Driver(fail='candidate', unsafe=True)
    try:
        switch(driver)
    except RuntimeError as error:
        assert str(error) == 'guarded agent upgrade requires manual recovery'
    else:
        raise AssertionError('unsafe rollback was accepted')
    assert driver.events[-2:] == ['record:manual_recovery_required', 'release']
    assert 'start-baseline' not in driver.events
    print('guarded switch preserved failure ordering and refused unsafe rollback')


if __name__ == '__main__':
    main()
