#!/usr/bin/env python3
"""Durable, reversible filesystem changes for a guarded agent switch."""
import json
import os
from pathlib import Path
import re
import stat

from t4panel_database_registry_writer import directory
from t4panel_guarded_upgrade_stage import clean_stage, publish, read, remove, stage
from t4panel_journal_start_guard import executable

HEX = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)


class UpgradeFiles:
    def __init__(self, current, pin, policy, dropin, baseline, candidate, old_hash, new_hash, guard,
                 *, existing_guard=False):
        self.current, self.pin, self.policy, self.dropin = map(Path, (current, pin, policy, dropin))
        self.baseline, self.candidate = map(Path, (baseline, candidate))
        if (os.geteuid() != 0 or not HEX.fullmatch(old_hash) or not HEX.fullmatch(new_hash)
                or old_hash == new_hash or not isinstance(guard, bytes) or not 0 < len(guard) <= 8192
                or any(not item.is_absolute() for item in (self.current, self.pin, self.policy, self.dropin,
                                                           self.baseline, self.candidate))
                or not isinstance(existing_guard, bool)
                or len({self.current, self.pin, self.policy, self.dropin}) != 4):
            raise ValueError('invalid guarded upgrade paths')
        self.old_hash, self.new_hash, self.guard = old_hash, new_hash, guard
        self.existing_guard = existing_guard
        self.old_pin = f'{old_hash}  {self.current}/t4panel-agent\n'.encode('ascii')
        self.new_pin = f'{new_hash}  {self.current}/t4panel-agent\n'.encode('ascii')
        self.policy_data = (json.dumps({'schema': 1, 'compatibleSha256': [new_hash]},
                                       separators=(',', ':')) + '\n').encode('ascii')
        self.baseline_policy = (json.dumps({'schema': 1, 'compatibleSha256': [old_hash]},
                                           separators=(',', ':')) + '\n').encode('ascii') if existing_guard else None
        self.baseline_dropin = guard if existing_guard else None

    def baseline_state(self):
        return str(self.baseline), self.old_pin, self.baseline_policy, self.baseline_dropin

    def releases(self):
        if executable(self.baseline / 't4panel-agent') != self.old_hash \
                or executable(self.candidate / 't4panel-agent') != self.new_hash:
            raise ValueError('guarded upgrade release changed')

    def link(self):
        parent = directory(self.current.parent, 0)
        try:
            info = os.stat(self.current.name, dir_fd=parent, follow_symlinks=False)
            if not stat.S_ISLNK(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1:
                raise ValueError('unsafe current agent link')
            target = os.readlink(self.current.name, dir_fd=parent)
            if target not in (str(self.baseline), str(self.candidate)):
                raise ValueError('current agent link is unfamiliar')
            return target
        finally:
            os.close(parent)

    def set_link(self, target, fault=lambda _stage: None):
        parent = directory(self.current.parent, 0)
        temporary = stage(self.current).name
        try:
            os.symlink(str(target), temporary, dir_fd=parent)
            fault('link:staged')
            os.replace(temporary, self.current.name, src_dir_fd=parent, dst_dir_fd=parent)
            os.fsync(parent)
            fault('link:published')
        finally:
            os.close(parent)

    def check_stage_names(self):
        allowed = {}
        for path in (self.current, self.pin, self.policy, self.dropin):
            allowed.setdefault(path.parent, set()).add(stage(path).name)
        for path, names in allowed.items():
            parent = directory(path, 0)
            try:
                with os.scandir(parent) as entries:
                    if any(item.name.startswith('.guard-upgrade-') and item.name not in names for item in entries):
                        raise RuntimeError('unrecognized guarded upgrade stage')
            finally:
                os.close(parent)

    def clean_stages(self):
        self.check_stage_names()
        policies = (self.policy_data, self.baseline_policy) if self.existing_guard else (self.policy_data,)
        for path, values, mode in ((self.policy, policies, 0o600),
                                   (self.dropin, (self.guard,), 0o644),
                                   (self.pin, (self.old_pin, self.new_pin), 0o644)):
            clean_stage(path, values, mode)
        parent = directory(self.current.parent, 0)
        temporary = stage(self.current).name
        try:
            try:
                info = os.stat(temporary, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                return
            if (not stat.S_ISLNK(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                    or os.readlink(temporary, dir_fd=parent) not in (str(self.baseline), str(self.candidate))):
                raise ValueError('unrecognized guarded upgrade link stage')
            os.unlink(temporary, dir_fd=parent)
            os.fsync(parent)
        finally:
            os.close(parent)

    def inspect(self):
        self.releases()
        link, pin = self.link(), read(self.pin, 0o644)
        policy = read(self.policy, 0o600, missing=True)
        dropin = read(self.dropin, 0o644, missing=True)
        if pin not in (self.old_pin, self.new_pin) or policy not in (self.baseline_policy, self.policy_data) \
                or dropin not in (self.baseline_dropin, self.guard):
            raise ValueError('guarded upgrade configuration is unfamiliar')
        return link, pin, policy, dropin

    def install(self, fault=lambda _stage: None):
        if self.inspect() != self.baseline_state():
            raise RuntimeError('guarded upgrade did not start from its baseline')
        self.check_stage_names()
        for path in (self.current, self.pin, self.policy, self.dropin):
            if os.path.lexists(stage(path)):
                raise RuntimeError('an earlier guarded upgrade stage is present')
        publish(self.policy, self.policy_data, 0o600, replace=self.existing_guard, fault=fault, label='policy')
        if not self.existing_guard:
            publish(self.dropin, self.guard, 0o644, replace=False, fault=fault, label='dropin')
        publish(self.pin, self.new_pin, 0o644, replace=True, fault=fault, label='pin')
        self.set_link(self.candidate, fault)
        if self.inspect() != (str(self.candidate), self.new_pin, self.policy_data, self.guard):
            raise RuntimeError('guarded upgrade publication is incomplete')

    def restore(self):
        self.inspect()
        self.clean_stages()
        self.set_link(self.baseline)
        publish(self.pin, self.old_pin, 0o644, replace=True)
        if self.existing_guard:
            publish(self.policy, self.baseline_policy, 0o600, replace=True)
        else:
            remove(self.dropin, self.guard, 0o644)
            remove(self.policy, self.policy_data, 0o600)
        if self.inspect() != self.baseline_state():
            raise RuntimeError('guarded upgrade baseline was not restored')
