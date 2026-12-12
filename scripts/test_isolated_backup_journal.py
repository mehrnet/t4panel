#!/usr/bin/env python3
"""Check journal-aware sets with the actual isolated backup verifier image."""

import t4panel_live_journal_format as wire
import t4panel_session_backup_format as session_wire
import t4panel_stopped_backup_set as stopped
from t4panel_backup_inventory import summarize
from t4panel_backup_rows import summarize as summarize_rows
from t4panel_update_snapshot import _write


def exercise(source, key_path, scratch, image, bot, operation, key, isolated):
    receipt, journal, session = source / 'set.json', source / 'journal.json', source / 'session.json'
    original = receipt.read_bytes()
    inventory = summarize(b'baseTables\t6974656D73\n')
    row_inventory = summarize_rows([('items', 1)])
    entry = {'schema': 1, 'botId': bot, 'operationId': 'c' * 32, 'digest': 'd' * 64,
             'status': 'unconfirmed', 'affectedRows': None}
    _write(journal, wire.build(bot, 'source', operation, stopped.journal_key(key), [entry]))
    try:
        receipt.write_bytes(stopped.make(source, bot, operation, key, 1700000000,
            defaults={'characterSet': 'utf8mb4', 'collation': 'utf8mb4_unicode_ci'},
            base_table_count=1, journal_zone='source', object_inventory=inventory, row_inventory=row_inventory))
        result = isolated.verify(bot, operation, source, key_path, scratch, image)
        assert result['verified'] and result['containerIsolated'] and result['writeJournalIncluded']
        assert result['databaseObjectsVerified'] and result['databaseRowsVerified']
        assert not result['telegramStateIncluded'] and not result['safeToActivate']
        saved = journal.read_bytes()
        journal.write_bytes(saved[:-1] + bytes([saved[-1] ^ 1]))
        try:
            try:
                isolated.verify(bot, operation, source, key_path, scratch, image)
            except (ValueError, RuntimeError, OSError):
                pass
            else:
                raise AssertionError('tampered journal backup was accepted')
        finally:
            journal.write_bytes(saved)
        _write(session, session_wire.build(bot, 'source', operation, stopped.session_key(key), 10, 20))
        receipt.write_bytes(stopped.make(source, bot, operation, key, 1700000000,
            defaults={'characterSet': 'utf8mb4', 'collation': 'utf8mb4_unicode_ci'},
            base_table_count=1, journal_zone='source', session_included=True,
            object_inventory=inventory, row_inventory=row_inventory))
        result = isolated.verify(bot, operation, source, key_path, scratch, image)
        assert result['writeJournalIncluded'] and result['sessionStateIncluded'] and result['databaseObjectsVerified']
        assert result['databaseRowsVerified']
        assert not result['safeToActivate']
    finally:
        receipt.write_bytes(original)
        journal.unlink()
        session.unlink(missing_ok=True)
