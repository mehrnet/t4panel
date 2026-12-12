#!/usr/bin/env python3
"""Exercise durable bot-specific session fences without touching host state."""
import os
from pathlib import Path
import tempfile

from t4panel_access_gate import change, set_denied
from t4panel_scheduler_control import control_lock

BOT, PEER = '8863203143', '8973044179'


def rejected(callback, exception):
    try:
        callback()
    except exception:
        return
    raise AssertionError('unsafe access gate operation was accepted')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-access-gate-') as name:
        root = Path(name)
        root.chmod(0o755)
        set_denied(BOT, root, True, owner=os.geteuid())
        marker = root / (BOT + '.denied')
        assert marker.is_file() and marker.stat().st_mode & 0o777 == 0o644
        assert not (root / (PEER + '.denied')).exists()
        rejected(lambda: set_denied(BOT, root, True, owner=os.geteuid()), FileExistsError)
        set_denied(BOT, root, False, owner=os.geteuid())
        assert not marker.exists()
        target = root / 'target'
        target.write_text('unchanged')
        marker.symlink_to(target)
        rejected(lambda: set_denied(BOT, root, False, owner=os.geteuid()), OSError)
        assert target.read_text() == 'unchanged'
        rejected(lambda: set_denied('12345', root, True, owner=os.geteuid()), ValueError)
        root.chmod(0o777)
        rejected(lambda: set_denied(PEER, root, True, owner=os.geteuid()), ValueError)
    check_serialized_changes()
    print('durable per-bot access fence and peer isolation passed')


def check_serialized_changes():
    with tempfile.TemporaryDirectory(prefix='t4panel-gate-control-') as name:
        root, owner = Path(name), os.geteuid()
        gate, control = root / 'gate', root / 'control'
        gate.mkdir(mode=0o755)
        control.mkdir(mode=0o755)
        change(BOT, gate, True, control_root=control, owner=owner)
        with control_lock(BOT, root=control, owner=owner):
            rejected(lambda: change(BOT, gate, False, control_root=control, owner=owner), RuntimeError)
            change(PEER, gate, True, control_root=control, owner=owner)
            change(PEER, gate, False, control_root=control, owner=owner)
        for suffix in ('.migration-intent', '.migration-fence'):
            marker = control / (BOT + suffix)
            marker.touch()
            rejected(lambda: change(BOT, gate, False, control_root=control, owner=owner), RuntimeError)
            assert (gate / (BOT + '.denied')).exists()
            marker.unlink()
        change(BOT, gate, False, control_root=control, owner=owner)
        assert not (gate / (BOT + '.denied')).exists()


if __name__ == '__main__':
    run()
