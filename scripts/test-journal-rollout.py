#!/usr/bin/env python3
"""Exercise journal rollout failure ordering without touching services."""
from contextlib import contextmanager

from t4panel_journal_rollout import activate


class Driver:
    def __init__(self, fail=None, rollback_fails=False):
        self.fail, self.rollback_fails, self.events = fail, rollback_fails, []

    def step(self, name):
        self.events.append(name)
        if self.fail == name:
            self.fail = None
            raise RuntimeError('injected')

    def check(self): self.step('check')
    def observe_before(self): self.step('observe'); return 'session'
    def verify_before(self, before): assert before == 'session'; self.step('baseline')
    def record(self, phase): self.step('record:' + phase)
    def stop(self): self.step('stop')
    def initialize(self): self.step('initialize')
    def configure(self): self.step('configure')
    def start(self): self.step('start')
    def verify_enabled(self, before): assert before == 'session'; self.step('enabled')

    def rollback_pristine(self):
        self.step('rollback')
        if self.rollback_fails:
            raise RuntimeError('journal no longer pristine')

    @contextmanager
    def hold(self):
        self.step('hold')
        try:
            yield
        finally:
            self.events.append('release')


def main():
    driver = Driver()
    assert activate(driver, check_only=True) == {'checked': True, 'activated': False}
    assert not any(event.startswith('record:') for event in driver.events)
    driver = Driver()
    assert activate(driver) == {'checked': True, 'activated': True}
    assert driver.events[-2:] == ['record:verified', 'release']
    for phase in ('stop', 'initialize', 'configure', 'start', 'enabled', 'record:verified'):
        driver = Driver(fail=phase)
        try:
            activate(driver)
        except RuntimeError as error:
            assert str(error) == 'injected'
        else:
            raise AssertionError('failed journal switch was accepted')
        assert driver.events[-2:] == ['record:baseline_restored', 'release']
        assert driver.events.count('rollback') == 1
    driver = Driver(fail='enabled', rollback_fails=True)
    try:
        activate(driver)
    except RuntimeError as error:
        assert str(error) == 'journal activation requires manual recovery'
    else:
        raise AssertionError('unsafe rollback was accepted')
    assert driver.events[-2:] == ['record:manual_recovery_required', 'release']
    assert driver.events.count('start') == 1
    print('journal switch failure ordering and conservative rollback passed')


if __name__ == '__main__':
    main()
