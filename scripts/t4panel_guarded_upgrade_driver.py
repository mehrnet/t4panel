#!/usr/bin/env python3
"""Bind guarded upgrade coordination to durable files and host-specific fences."""
import os

from t4panel_guarded_upgrade_stage import stage


class Driver:
    def __init__(self, files, record, host):
        self.files, self.ledger, self.host = files, record, host

    def check(self):
        self.host.check()
        if self.ledger.load(missing=True) is not None:
            raise RuntimeError('an earlier guarded upgrade requires reconciliation')
        if self.files.inspect() != (str(self.files.baseline), self.files.old_pin, None, None):
            raise RuntimeError('guarded upgrade baseline differs from expected')
        self.settled()

    def settled(self):
        self.files_settled()
        if os.path.lexists(stage(self.ledger.path)):
            raise RuntimeError('a guarded upgrade record requires reconciliation')

    def files_settled(self):
        self.files.check_stage_names()
        paths = (self.files.current, self.files.pin, self.files.policy, self.files.dropin)
        if any(os.path.lexists(stage(path)) for path in paths):
            raise RuntimeError('a guarded upgrade stage requires reconciliation')

    def check_recovery(self):
        self.host.check_recovery()
        self.ledger.load()
        self.files.inspect()
        self.files.check_stage_names()

    def recovery_phase(self): return self.ledger.load()
    def prepare_recovery(self): self.ledger.clean_pending()
    def hold(self): return self.host.hold()
    def offline(self): return self.host.offline()
    def observe(self): return self.host.observe()
    def verify_baseline(self, before):
        if self.files.inspect() != (str(self.files.baseline), self.files.old_pin, None, None):
            raise RuntimeError('baseline configuration differs from expected')
        self.files_settled()
        self.host.verify_baseline(before)

    def verify_candidate(self, before):
        if self.files.inspect() != (str(self.files.candidate), self.files.new_pin,
                                    self.files.policy_data, self.files.guard):
            raise RuntimeError('candidate configuration differs from expected')
        self.files_settled()
        self.host.verify_candidate(before)
    def confirm_baseline(self):
        if self.files.inspect() != (str(self.files.baseline), self.files.old_pin, None, None):
            raise RuntimeError('restored baseline configuration differs from expected')
        self.settled()
        self.host.confirm_baseline()

    def confirm_candidate(self):
        if self.files.inspect() != (str(self.files.candidate), self.files.new_pin,
                                    self.files.policy_data, self.files.guard):
            raise RuntimeError('guarded candidate configuration differs from expected')
        self.settled()
        self.host.confirm_candidate()
    def stop(self): self.host.stop()
    def reload(self): self.host.reload()
    def start_baseline(self): self.host.start_baseline()
    def start_candidate(self): self.host.start_candidate()

    def record(self, phase):
        self.ledger.save(phase)
        self.host.interrupt('record:' + phase)

    def install(self):
        self.files.install(self.host.interrupt)
        self.host.interrupt('install')

    def restore(self):
        self.files.restore()
