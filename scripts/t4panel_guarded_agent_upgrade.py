#!/usr/bin/env python3
"""Order a guarded agent switch without releasing the bots' control fences."""


def restore(driver, before):
    driver.stop()
    with driver.offline():
        driver.restore()
    driver.reload()
    driver.start_baseline()
    driver.verify_baseline(before)
    driver.record('baseline_restored')


def switch(driver, *, check_only=False):
    """The driver validates exact releases and owns every durable state change."""
    driver.check()
    with driver.hold():
        driver.check()
        before = driver.observe()
        driver.verify_baseline(before)
        if check_only:
            return {'checked': True, 'activated': False}
        driver.record('prepared')
        try:
            driver.stop()
            driver.record('stopped')
            with driver.offline():
                driver.install()
            driver.record('configured')
            driver.reload()
            driver.start_candidate()
            driver.verify_candidate(before)
            driver.record('verified')
            return {'checked': True, 'activated': True}
        except BaseException as original:
            try:
                restore(driver, before)
            except BaseException as recovery:
                try:
                    driver.record('manual_recovery_required')
                except BaseException:
                    pass
                raise RuntimeError('guarded agent upgrade requires manual recovery') from recovery
            raise original


def recover(driver):
    """Reconcile a recorded interrupted switch under the same bot fences."""
    driver.check_recovery()
    with driver.hold():
        driver.check_recovery()
        phase = driver.recovery_phase()
        driver.prepare_recovery()
        if phase == 'verified':
            driver.confirm_candidate()
            return {'recovered': False, 'active': 'candidate'}
        if phase == 'baseline_restored':
            driver.confirm_baseline()
            return {'recovered': False, 'active': 'baseline'}
        if phase not in ('prepared', 'stopped', 'configured', 'manual_recovery_required'):
            raise RuntimeError('unrecognized guarded upgrade phase')
        try:
            driver.stop()
            with driver.offline():
                driver.restore()
            driver.reload()
            driver.start_baseline()
            driver.confirm_baseline()
            driver.record('baseline_restored')
            return {'recovered': True, 'active': 'baseline'}
        except BaseException as error:
            try:
                driver.record('manual_recovery_required')
            except BaseException:
                pass
            raise RuntimeError('guarded agent upgrade requires manual recovery') from error
