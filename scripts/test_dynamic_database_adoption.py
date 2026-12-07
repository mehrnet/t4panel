"""Exercise adoption alongside an independent agent and disposable MariaDB."""
import fcntl
import grp
import importlib.util
from pathlib import Path

from t4panel_database_registry_writer import update as update_binding

SPEC = importlib.util.spec_from_file_location("adoption", Path(__file__).with_name("adopt-mutation-fence.py"))
adoption = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(adoption)
FIRST, PEER = "8863203143", "8973044179"


def exercise_adoption(base, path, locks, first, binding, save):
    info = (locks / f"{PEER}.lock").stat()
    try:
        update_binding(PEER, None, binding, path=path, fences=locks)
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("registry writer accepted an unsealed lock")
    group = grp.getgrgid(info.st_gid).gr_name
    with (locks / f"{PEER}.lock").open("r") as held:
        fcntl.flock(held, fcntl.LOCK_SH | fcntl.LOCK_NB)
        try:
            adoption.adopt(PEER, info.st_dev, info.st_ino, locks, group)
        except BlockingIOError:
            pass
        else:
            raise AssertionError("adoption overlapped a mutation")
        save(base, FIRST, first, "first", "peer-draining")
    assert adoption.adopt(PEER, info.st_dev, info.st_ino, locks, group)["created"]
    save(base, FIRST, first, "peer-draining", "first")
