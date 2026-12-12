#!/usr/bin/env python3
"""Check session preservation, downgrade rejection and interrupted preparation."""
import json
from pathlib import Path

import t4panel_recovery_complete as complete
from t4panel_recovery_complete_verify import verify
import t4panel_session_transfer_format as sessions


def prepare(captured, workspace, mapping, key_path, fixture, session, *, fault=lambda _stage: None):
    header = json.loads((captured / 'closed.json').read_bytes())
    archive = captured / 'telegram' / f'telegram-state-{fixture.BOT}-{fixture.PAIR.OPERATION}.tar.gz'
    return complete.prepare(captured / 'source', workspace, *fixture.COMMON, key_path, mapping,
                            archive, header['telegramTag'], fixture.TOKEN, session=session, fault=fault)


def interrupted(captured, root, mapping, key_path, fixture, session, changed, boundary):
    workspace = root / ('session-package-' + boundary)
    workspace.mkdir(mode=0o700)
    def fail(point):
        if point == boundary:
            raise RuntimeError('injected interruption')
    fixture.LIVE.denied(lambda: prepare(captured, workspace, mapping, key_path, fixture, session, fault=fail))
    fixture.LIVE.denied(lambda: prepare(captured, workspace, mapping, key_path, fixture, changed))
    result = prepare(captured, workspace, mapping, key_path, fixture, session)
    assert result['sessionStateIncluded'] and not result['safeToActivate']
    assert (result.get('resumed') if boundary == 'ready_sealed' else result.get('reused'))
    assert (Path(result['path']) / 'session.json').read_bytes() == session


def exercise(captured, workspace, mapping, key_path, fixture):
    package = workspace / complete.names(fixture.BOT, fixture.PAIR.OPERATION)[1]
    session = (captured / 'session.json').read_bytes()
    assert verify(package, *fixture.COMMON, fixture.TOKEN)['sessionStateIncluded']
    assert (package / 'session.json').read_bytes() == session
    changed = sessions.encoded(sessions.build(*fixture.COMMON, 124, 456))
    fixture.LIVE.denied(lambda: prepare(captured, workspace, mapping, key_path, fixture, changed))
    fixture.LIVE.denied(lambda: prepare(captured, workspace, mapping, key_path, fixture, None))
    for boundary in ('ready_sealed', 'after_publish'):
        interrupted(captured, workspace.parent, mapping, key_path, fixture, session, changed, boundary)
