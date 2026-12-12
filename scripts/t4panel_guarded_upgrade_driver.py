#!/usr/bin/env python3
"""Bind guarded upgrade coordination to durable files and host-specific fences."""


class Driver:
    def __init__(self, files, record, host):
        self.files, self.ledger, self.host = files, record, host

    def check(self):
        self.host.check()
        if self.ledger.load(missing=True) is not None:
            raise RuntimeError('an earlier guarded upgrade requires reconciliation')
        if self.files.inspect() != (str(self.files.baseline), self.files.old_pin, None, None):
            raise RuntimeError('guarded upgrade baseline differs from expected')
        self.files.check_stage_names()

    def check_recovery(self):
        self.host.check_recovery()
        self.ledger.load()
        self.files.inspect()
        self.files.check_stage_names()

    def recovery_phase(self): return self.ledger.load()
    def hold(self): return self.host.hold()
    def offline(self): return self.host.offline()
    def observe(self): return self.host.observe()
    def verify_baseline(self, before): self.host.verify_baseline(before)
    def verify_candidate(self, before): self.host.verify_candidate(before)
    def confirm_baseline(self): self.host.confirm_baseline()
    def confirm_candidate(self): self.host.confirm_candidate()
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
