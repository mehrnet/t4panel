#!/usr/bin/env python3
"""Probe detached cron descendants in one disposable delegated systemd service."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


SANDBOX = ["--property=ProtectSystem=strict", "--property=ProtectHome=yes",
           "--property=PrivateTmp=yes", "--property=NoNewPrivileges=yes",
           "--property=CapabilityBoundingSet=CAP_DAC_READ_SEARCH CAP_SETUID CAP_SETGID",
           "--property=AmbientCapabilities=CAP_DAC_READ_SEARCH CAP_SETUID CAP_SETGID"]


def command(args, *, check=True):
    return subprocess.run(args, check=check, text=True, capture_output=True, timeout=30)


def service_cgroup():
    lines = Path("/proc/self/cgroup").read_text().splitlines()
    paths = [line[3:] for line in lines if line.startswith("0::/")]
    if len(paths) != 1 or ".." in Path(paths[0]).parts:
        raise RuntimeError("unified cgroup v2 is required")
    return Path("/sys/fs/cgroup") / paths[0].lstrip("/")


def populated(group):
    fields = dict(line.split() for line in (group / "cgroup.events").read_text().splitlines())
    if fields.get("populated") not in ("0", "1"):
        raise RuntimeError("invalid cgroup population state")
    return fields["populated"] == "1"


def exercise():
    parent = service_cgroup()
    if not (parent / "cgroup.controllers").is_file():
        raise RuntimeError("service cgroup is not delegated")
    group = parent / "t4panel-ci-job"
    group.mkdir()
    try:
        def join_group():
            (group / "cgroup.procs").write_text(str(os.getpid()))

        script = ("import os,time; pid=os.fork(); "
                  "(os.setsid(),time.sleep(4),os._exit(0)) if pid==0 else os._exit(0)")
        process = subprocess.Popen([sys.executable, "-c", script], preexec_fn=join_group,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        if process.wait(timeout=10) != 0:
            raise RuntimeError("synthetic cron parent failed")
        if not populated(group):
            raise AssertionError("detached descendant disappeared from the job cgroup")
        deadline = time.monotonic() + 10
        while populated(group):
            if time.monotonic() >= deadline:
                raise RuntimeError("synthetic cron descendant did not drain")
            time.sleep(0.1)
        print("detached descendant remained visible until it exited")
    finally:
        group.rmdir()


def wait_file(path, timeout):
    deadline = time.monotonic() + timeout
    while not path.is_file():
        if time.monotonic() >= deadline:
            raise RuntimeError(f"missing delegated scheduler marker: {path.name}")
        time.sleep(0.1)


def restart_worker(directory):
    directory = Path(directory)
    group = service_cgroup() / "t4panel-ci-restart-job"
    started = directory / "started"
    if not started.exists():
        group.mkdir()

        def join_group():
            (group / "cgroup.procs").write_text(str(os.getpid()))

        script = ("import os,time; pid=os.fork(); "
                  "(os.setsid(),time.sleep(20),os._exit(0)) if pid==0 else os._exit(0)")
        process = subprocess.Popen([sys.executable, "-c", script], preexec_fn=join_group,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        if process.wait(timeout=10) != 0 or not populated(group):
            raise RuntimeError("could not start the synthetic restart descendant")
        started.write_text("started\n")
    else:
        if not populated(group):
            raise RuntimeError("restart lost the surviving descendant")
        (directory / "recovered").write_text("recovered\n")
        deadline = time.monotonic() + 30
        while populated(group):
            if time.monotonic() >= deadline:
                raise RuntimeError("restart descendant did not drain")
            time.sleep(0.1)
        group.rmdir()
        (directory / "drained").write_text("drained\n")
    while True:
        time.sleep(1)


def exercise_restart(script_path):
    unit = f"t4panel-ci-cgroup-restart-{os.getpid()}.service"
    with tempfile.TemporaryDirectory(prefix="t4panel-cgroup-restart-", dir="/run") as temporary:
        root = Path(temporary)
        try:
            command(["systemd-run", f"--unit={unit}", "--property=Delegate=yes",
                     "--property=KillMode=process", "--property=TimeoutStopSec=5", *SANDBOX,
                     f"--property=ReadWritePaths={root}",
                     sys.executable, str(script_path), "--restart-worker", str(root)])
            wait_file(root / "started", 15)
            command(["systemctl", "restart", unit])
            wait_file(root / "recovered", 15)
            wait_file(root / "drained", 30)
        finally:
            subprocess.run(["systemctl", "stop", unit], check=False, capture_output=True, timeout=15)
            subprocess.run(["systemctl", "reset-failed", unit], check=False, capture_output=True, timeout=15)
    print("delegated job cgroup survived service restart until its descendant drained")


def main():
    if os.geteuid() != 0 or not Path("/run/systemd/system").is_dir():
        raise RuntimeError("probe requires an isolated root systemd host")
    if sys.argv[1:] == ["--inside"]:
        exercise()
        return
    if len(sys.argv) == 3 and sys.argv[1] == "--restart-worker":
        restart_worker(sys.argv[2])
        return
    with tempfile.TemporaryDirectory(prefix="t4panel-cgroup-script-", dir="/run") as temporary:
        root = Path(temporary)
        root.chmod(0o755)
        script_path = root / "probe.py"
        shutil.copyfile(Path(__file__).resolve(), script_path)
        script_path.chmod(0o644)
        unit = f"t4panel-ci-cgroup-{os.getpid()}.service"
        result = command(["systemd-run", "--wait", "--collect", "--pipe", f"--unit={unit}",
                          "--property=Delegate=yes", "--property=KillMode=process", *SANDBOX,
                          sys.executable, str(script_path), "--inside"], check=False)
        if result.returncode:
            raise RuntimeError(f"delegated cgroup probe failed: {result.stderr}{result.stdout}")
        print(result.stdout.strip())
        exercise_restart(script_path)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"scheduler cgroup probe: {error}", file=sys.stderr)
        raise SystemExit(1)
