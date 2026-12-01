#!/usr/bin/env python3
"""Exercise first-install state provisioning on disposable directories."""
import importlib.util
import fcntl
import json
from pathlib import Path
import tempfile

script = Path(__file__).with_name('provision-scheduler-state.py')
spec = importlib.util.spec_from_file_location('scheduler_provision', script)
provision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(provision)


def rejected(config, state, runtime):
    try:
        provision.provision(config, state, runtime)
    except (OSError, ValueError, PermissionError):
        return
    raise AssertionError('unsafe scheduler state provisioning was accepted')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-scheduler-provision-') as name:
        root = Path(name)
        config, state, runtime = root / 'config', root / 'state', root / 'runtime'
        config.mkdir(mode=0o755)
        state.mkdir(mode=0o700)
        runtime.mkdir(mode=0o750)
        (state / 'unexpected').write_text('old state')
        rejected(config, state, runtime)
        (state / 'unexpected').unlink()
        with (runtime / 'scheduler.lock').open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            rejected(config, state, runtime)
        provision.provision(config, state, runtime)
        for path in (config / provision.SEAL, state / provision.JOURNAL, state / provision.MARKER):
            assert json.loads(path.read_text()) == {'schema': 1, 'bots': []}
            assert path.stat().st_mode & 0o777 == 0o600
        rejected(config, state, runtime)
        for path in state.iterdir():
            path.unlink()
        rejected(config, state, runtime)  # Existing seal prevents reset after loss.
        (config / provision.SEAL).unlink()
        state.chmod(0o777)
        rejected(config, state, runtime)
        state.chmod(0o700)
        link = root / 'linked-state'
        link.symlink_to(state, target_is_directory=True)
        rejected(config, link, runtime)
        assert not list(state.iterdir())
        upgrade_existing(config, state, runtime)
    print('scheduler first-install provisioning and refusal checks passed')


def upgrade_existing(config, state, runtime):
    journal, marker = state / provision.JOURNAL, state / provision.MARKER
    original = b'{"schema":1,"bots":["8863203143"]}\n'
    journal.write_bytes(original)
    marker.write_bytes(provision.EMPTY)
    journal.chmod(0o600)
    marker.chmod(0o600)
    journal.write_bytes(b'{"schema":1,"schema":1,"bots":[]}')
    try:
        provision.provision(config, state, runtime, existing=True)
    except ValueError:
        pass
    else:
        raise AssertionError('upgrade accepted duplicate journal fields')
    assert not (config / provision.SEAL).exists()
    journal.write_bytes(b'{"schema":1,"bots":["0123"]}')
    try:
        provision.provision(config, state, runtime, existing=True)
    except ValueError:
        pass
    else:
        raise AssertionError('upgrade accepted an invalid bot ID')
    journal.write_bytes(original)
    journal.rename(state / 'journal-target')
    journal.symlink_to(state / 'journal-target')
    try:
        provision.provision(config, state, runtime, existing=True)
    except OSError:
        pass
    else:
        raise AssertionError('upgrade followed a journal symlink')
    journal.unlink()
    (state / 'journal-target').rename(journal)
    marker.chmod(0o644)
    try:
        provision.provision(config, state, runtime, existing=True)
    except ValueError:
        pass
    else:
        raise AssertionError('upgrade accepted an unsafe marker')
    marker.chmod(0o600)
    provision.provision(config, state, runtime, existing=True)
    assert journal.read_bytes() == original
    assert marker.read_bytes() == provision.EMPTY
    assert (config / provision.SEAL).read_bytes() == provision.EMPTY


if __name__ == '__main__':
    run()
