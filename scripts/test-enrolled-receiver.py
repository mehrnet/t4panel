"""Exercise a seven-tenant receiver on a disposable root-owned CI runner."""
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from t4panel_scheduler_roster import enrolled_bots, PILOT_BOTS
from t4panel_update_roster import read
from t4panel_update_server import Server
from t4panel_update_supervisor import Supervisor


def main():
    bots = sorted(PILOT_BOTS) + [str(7100000000 + n) for n in range(5)]
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        enrollment = root / 'tenants.json'
        assert enrolled_bots(enrollment) == PILOT_BOTS
        enrollment.write_text(json.dumps(bots))
        enrollment.chmod(0o600)
        assert enrolled_bots(enrollment) == set(bots)
        roster = root / 'bots.json'
        roster.write_text(json.dumps({'schema': 1, 'botIds': bots}))
        roster.chmod(0o600)
        with patch('t4panel_lifecycle.enrolled_bots', lambda: enrolled_bots(enrollment)), \
                patch('t4panel_update_server.enrolled_bots', lambda: enrolled_bots(enrollment)):
            assert read(roster) == tuple(bots)
            supervisor = Supervisor(bots[:2], lambda _: {'state': 'idle'})
            try:
                with Server(('127.0.0.1', 0), root, root, bots=set(bots[:2])) as server:
                    server.add_bots(bots[2:])
                    supervisor.add(bots[2:])
                    assert set(supervisor.bots) == server.bots == set(bots)
                    try:
                        server.add_bots(['7200000000'])
                    except ValueError:
                        pass
                    else:
                        raise AssertionError('unenrolled receiver was accepted')
            finally:
                supervisor.close()
        enrollment.chmod(0o666)
        try:
            enrolled_bots(enrollment)
        except ValueError:
            pass
        else:
            raise AssertionError('writable enrollment was accepted')


if __name__ == '__main__':
    assert os.geteuid() == 0
    main()
