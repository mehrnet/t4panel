#!/usr/bin/env python3
"""Coordinate a first tracked-write journal switch while mutations are fenced."""


def activate(driver, *, check_only=False):
    """The driver owns scope checks, durable records, service actions and held locks."""
    driver.check()
    with driver.hold():
        driver.check()
        before = driver.observe_before()
        driver.verify_before(before)
        if check_only:
            return {'checked': True, 'activated': False}
        driver.record('prepared')
        try:
            driver.stop(); driver.record('stopped')
            driver.initialize(); driver.record('initialized')
            driver.configure(); driver.record('configured')
            driver.start(); driver.verify_enabled(before)
            driver.record('verified')
            return {'checked': True, 'activated': True}
        except BaseException as original:
            try:
                driver.stop()
                driver.rollback_pristine()
                driver.start(); driver.verify_before(before)
                driver.record('baseline_restored')
            except BaseException as recovery:
                try:
                    driver.record('manual_recovery_required')
                except BaseException:
                    pass
                raise RuntimeError('journal activation requires manual recovery') from recovery
            raise original
