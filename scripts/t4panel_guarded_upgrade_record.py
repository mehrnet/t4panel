#!/usr/bin/env python3
"""Persist the identity and phase of one guarded agent upgrade."""
import hashlib
import json
from pathlib import Path

from t4panel_guarded_upgrade_stage import clean_stage, publish, read
from t4panel_telegram_install_paths import private_root
from t4panel_webhook_config import unique_fields

PHASES = ('prepared', 'stopped', 'configured', 'verified', 'baseline_restored', 'manual_recovery_required')


class Record:
    def __init__(self, root, files, *, fault=lambda _stage: None):
        self.root = private_root(Path(root), 0)
        self.path = self.root / 'upgrade.json'
        self.fault = fault
        if self.root in {path.parent for path in (files.current, files.pin, files.policy, files.dropin)}:
            raise ValueError('upgrade record must use a separate directory')
        self.identity = {'schema': 1, 'baseline': str(files.baseline), 'candidate': str(files.candidate),
                         'oldSha256': files.old_hash, 'newSha256': files.new_hash,
                         'current': str(files.current), 'pin': str(files.pin), 'policy': str(files.policy),
                         'dropin': str(files.dropin), 'guardSha256': hashlib.sha256(files.guard).hexdigest()}
        if files.existing_guard:
            self.identity['existingGuard'] = True

    def encoded(self, phase):
        if phase not in PHASES:
            raise ValueError('invalid guarded upgrade phase')
        return (json.dumps({**self.identity, 'phase': phase}, sort_keys=True, separators=(',', ':')) + '\n').encode()

    def load(self, *, missing=False):
        private_root(self.root, 0)
        raw = read(self.path, 0o600, missing=missing)
        if raw is None:
            return None
        data = json.loads(raw, object_pairs_hook=unique_fields)
        phase = data.get('phase') if isinstance(data, dict) else None
        if phase not in PHASES or raw != self.encoded(phase):
            raise ValueError('guarded upgrade record does not match the requested release')
        return phase

    def save(self, phase):
        current = self.load(missing=True)
        if (phase == 'prepared') != (current is None):
            raise RuntimeError('guarded upgrade record already exists or is missing')
        clean_stage(self.path, tuple(self.encoded(item) for item in PHASES), 0o600)
        publish(self.path, self.encoded(phase), 0o600, replace=current is not None,
                fault=lambda boundary: self.fault(phase + ':' + boundary), label='record')

    def clean_pending(self):
        self.load()
        clean_stage(self.path, tuple(self.encoded(item) for item in PHASES), 0o600)
