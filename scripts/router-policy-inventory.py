"""Load root-owned readiness and agent policies into safe router inputs."""
import hashlib
import importlib.util
import json
import os
import re
import stat
from pathlib import Path

BOT_MARKER = re.compile(r"^([1-9][0-9]{0,19})-public-ready$")
SERVICE = re.compile(r"^t4panel-router\.service$")
NGINX = "/usr/sbin/nginx"


def load_renderer():
    source = Path(__file__).with_name("render-public-router.py")
    spec = importlib.util.spec_from_file_location("t4panel_public_router", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def checked_config(path):
    metadata = path.lstat()
    if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0
            or metadata.st_mode & 0o022 or metadata.st_size > 16 * 1024):
        raise ValueError("router config must be a root-owned, non-writable regular file")
    config = json.loads(path.read_text())
    keys = {"zoneDomain", "worktreeRoot", "runRoot", "readyRoot", "listen", "pidFile",
            "policyRoot", "configPath", "appliedPath", "lockPath", "nginxPath", "serviceName"}
    if not isinstance(config, dict) or set(config) != keys:
        raise ValueError("router config has an invalid shape")
    for key in keys - {"zoneDomain", "listen", "serviceName"}:
        value = config[key]
        if not isinstance(value, str) or not Path(value).is_absolute() or "\x00" in value:
            raise ValueError(f"{key} must be an absolute path")
    if not SERVICE.fullmatch(config["serviceName"]):
        raise ValueError("serviceName must be t4panel-router.service")
    if config["runRoot"] != "/run":
        raise ValueError("runRoot must match the router's systemd runtime directory")
    if config["nginxPath"] != NGINX or not Path(NGINX).is_file() or not os.access(NGINX, os.X_OK):
        raise ValueError("nginxPath must be the installed /usr/sbin/nginx binary")
    return config


def secure_directory(path, private=False, root_owned=True):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    metadata = os.fstat(descriptor)
    denied = metadata.st_mode & (0o077 if private else 0o022)
    if not stat.S_ISDIR(metadata.st_mode) or (root_owned and metadata.st_uid != 0) or denied:
        os.close(descriptor)
        raise ValueError(f"unsafe router directory: {path}")
    return descriptor


def read_policy(module, root_fd, bot):
    try:
        descriptor = os.open(f"{bot}.json", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=root_fd)
    except FileNotFoundError:
        return [], hashlib.sha256(b'{"blocked_paths":[]}').hexdigest()
    with os.fdopen(descriptor, "rb") as source:
        metadata = os.fstat(source.fileno())
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1
                or metadata.st_mode & 0o077 or metadata.st_size > 64 * 1024):
            raise ValueError(f"unsafe policy file for bot {bot}")
        document = json.loads(source.read(64 * 1024 + 1))
    if not isinstance(document, dict) or set(document) != {"blocked_paths"}:
        raise ValueError(f"invalid policy document for bot {bot}")
    paths = module.checked_blocked(document["blocked_paths"])
    canonical = json.dumps({"blocked_paths": paths}, separators=(",", ":")).encode()
    return paths, hashlib.sha256(canonical).hexdigest()


def inventory(module, config):
    descriptors = []
    bots, revisions = [], {}
    try:
        ready_fd = secure_directory(Path(config["readyRoot"]))
        descriptors.append(ready_fd)
        worktrees_fd = secure_directory(Path(config["worktreeRoot"]))
        descriptors.append(worktrees_fd)
        policies_fd = secure_directory(Path(config["policyRoot"]), private=True, root_owned=False)
        descriptors.append(policies_fd)
        for name in os.listdir(ready_fd):
            match = BOT_MARKER.fullmatch(name)
            if not match:
                continue
            bot = match.group(1)
            marker = os.stat(name, dir_fd=ready_fd, follow_symlinks=False)
            if (not stat.S_ISREG(marker.st_mode) or marker.st_uid != 0
                    or marker.st_mode & 0o022):
                raise ValueError(f"unsafe public-ready entry for bot {bot}")
            try:
                tree = os.stat(bot, dir_fd=worktrees_fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(tree.st_mode):
                raise ValueError(f"unsafe public worktree for bot {bot}")
            paths, revision = read_policy(module, policies_fd, bot)
            bots.append({"botId": bot, "blockedPaths": paths})
            revisions[bot] = revision
    finally:
        for descriptor in descriptors:
            os.close(descriptor)
    bots.sort(key=lambda item: int(item["botId"]))
    return {"bots": bots}, revisions
