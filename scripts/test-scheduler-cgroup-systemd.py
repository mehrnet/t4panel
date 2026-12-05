#!/usr/bin/env python3
"""Probe detached cron descendants in one disposable delegated systemd service."""
import os
from pathlib import Path
import subprocess
import sys
import time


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


def main():
    if os.geteuid() != 0 or not Path("/run/systemd/system").is_dir():
        raise RuntimeError("probe requires an isolated root systemd host")
    if sys.argv[1:] == ["--inside"]:
        exercise()
        return
    unit = f"t4panel-ci-cgroup-{os.getpid()}.service"
    result = command(["systemd-run", "--wait", "--collect", "--pipe", f"--unit={unit}",
                      "--property=Delegate=yes", "--property=KillMode=process",
                      sys.executable, str(Path(__file__).resolve()), "--inside"], check=False)
    if result.returncode:
        raise RuntimeError(f"delegated cgroup probe failed: {result.stderr}{result.stdout}")
    print(result.stdout.strip())


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"scheduler cgroup probe: {error}", file=sys.stderr)
        raise SystemExit(1)
