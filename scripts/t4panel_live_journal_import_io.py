#!/usr/bin/env python3
"""Durable, bot-scoped markers and staged records for a live journal import."""
import json
import os

from t4panel_live_recovery import AgentJournal
from t4panel_webhook_config import unique_fields
from t4panel_write_transfer_format import MAX_RECORDS, OPERATION, encoded, record
from t4panel_write_transfer_io import read_file, scan


class ImportJournal(AgentJournal):
    def marker_name(self, bot):
        return '.import-pending-' + bot

    def marker_stage(self, bot, operation):
        return '.bot-import-marker-' + bot + '-' + operation + '.tmp'

    def pending_bot(self, bot, expected):
        name = self.marker_name(bot)
        try:
            data = read_file(self.directory, name, 0, self.device, 4096, links=(1, 2))
        except FileNotFoundError:
            return None
        if data != expected:
            raise RuntimeError('a different bot journal import is incomplete')
        return os.stat(name, dir_fd=self.directory, follow_symlinks=False)

    def clean_marker_stage(self, bot, operation, expected, pending):
        prefix, wanted = '.bot-import-marker-' + bot + '-', self.marker_stage(bot, operation)
        names = []
        with scan(self.directory) as entries:
            for entry in entries:
                if entry.name.startswith(prefix):
                    names.append(entry.name)
                    if len(names) > 1:
                        raise RuntimeError('unclaimed bot import marker stage')
        if any(name != wanted for name in names) or len(names) > 1:
            raise RuntimeError('unclaimed bot import marker stage')
        if not names:
            if pending is not None and pending.st_nlink != 1:
                raise ValueError('incomplete bot import marker link')
            return
        raw = read_file(self.directory, wanted, 0, self.device, 4096, links=(1, 2))
        info = os.stat(wanted, dir_fd=self.directory, follow_symlinks=False)
        if raw != expected or (pending is None and info.st_nlink != 1):
            raise ValueError('invalid bot import marker stage')
        if pending is not None and (info.st_nlink != 2 or (info.st_dev, info.st_ino) != (pending.st_dev, pending.st_ino)):
            raise ValueError('bot import marker stage changed')
        os.unlink(wanted, dir_fd=self.directory)
        os.fsync(self.directory)

    def prepare_bot_marker(self, bot, operation, expected, fault):
        stage, target = self.marker_stage(bot, operation), self.marker_name(bot)
        self.create(stage, expected, 0)
        fault('marker_staged')
        os.link(stage, target, src_dir_fd=self.directory, dst_dir_fd=self.directory, follow_symlinks=False)
        fault('marker_linked')
        os.unlink(stage, dir_fd=self.directory)
        os.fsync(self.directory)
        fault('marker_sealed')

    def clean_record_stages(self, bot, operation):
        prefix = '.bot-import-' + bot + '-'
        names = []
        with scan(self.directory) as entries:
            for entry in entries:
                if entry.name.startswith(prefix):
                    names.append(entry.name)
                    if len(names) > MAX_RECORDS:
                        raise ValueError('too many bot import stages')
        for name in names:
            start = prefix + operation + '-'
            if not name.startswith(start) or not name.endswith('.tmp'):
                raise RuntimeError('unclaimed bot import record stage')
            item_id = name[len(start):-4]
            if not OPERATION.fullmatch(item_id):
                raise ValueError('invalid bot import record stage')
            data = read_file(self.directory, name, self.owner, self.device, 4096, links=(1, 2))
            item = record(json.loads(data, object_pairs_hook=unique_fields), bot)
            if item['operationId'] != item_id:
                raise ValueError('bot import stage identity changed')
            self.clean_record_stage(name, bot, item)
        if names:
            os.fsync(self.directory)

    def clean_record_stage(self, name, bot, item):
        info = os.stat(name, dir_fd=self.directory, follow_symlinks=False)
        target = bot + '.' + item['operationId'] + '.json'
        try:
            other = os.stat(target, dir_fd=self.directory, follow_symlinks=False)
        except FileNotFoundError:
            if info.st_nlink != 1:
                raise ValueError('missing linked bot import record') from None
        else:
            if info.st_nlink == 2 and (info.st_dev, info.st_ino) != (other.st_dev, other.st_ino):
                raise ValueError('bot import record link changed')
            if info.st_nlink == 1 and other.st_nlink != 1:
                raise ValueError('unexpected bot import record link')
            current = read_file(self.directory, target, self.owner, self.device, 4096, links=(1, 2))
            if record(json.loads(current, object_pairs_hook=unique_fields), bot) != item:
                raise ValueError('conflicting staged bot import record')
        os.unlink(name, dir_fd=self.directory)

    def publish_bot(self, bot, operation, item, fault):
        target = bot + '.' + item['operationId'] + '.json'
        temporary = '.bot-import-' + bot + '-' + operation + '-' + item['operationId'] + '.tmp'
        self.create(temporary, encoded(item), self.owner)
        fault('record_staged')
        os.link(temporary, target, src_dir_fd=self.directory, dst_dir_fd=self.directory, follow_symlinks=False)
        fault('record_linked')
        os.unlink(temporary, dir_fd=self.directory)
        os.fsync(self.directory)
        fault('record_sealed')
