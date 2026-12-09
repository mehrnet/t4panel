#!/usr/bin/env python3
"""Validate file names, link targets and manifests for offline bot backups."""
import hashlib
import json
import os
import posixpath
import re
import stat

import t4panel_backup_metadata_validate as metadata

MAX_FILES = 100000
MAX_TOTAL = 20 * 1024 * 1024 * 1024
MAX_FILE = 2 * 1024 * 1024 * 1024
MAX_MANIFEST = 32 * 1024 * 1024
HASH = re.compile(r"^[0-9a-f]{64}$")
BOT = re.compile(r"^[1-9][0-9]{0,19}$")
DATABASE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_$]{0,63}$")


def safe_path(path):
    if (not isinstance(path, str) or not path or len(path.encode("utf-8")) > 4096
            or path.startswith("/") or "\\" in path or "\0" in path
            or any(part in ("", ".", "..") for part in path.split("/"))):
        raise ValueError("unsafe backup path")
    return path


def safe_link(path, target):
    if (not isinstance(target, str) or not target or target.startswith("/")
            or "\\" in target or "\0" in target or len(target.encode("utf-8")) > 4096):
        raise ValueError("unsafe backup symlink")
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
    if resolved == ".." or resolved.startswith("../"):
        raise ValueError("backup symlink escapes the worktree")
    return target


def validate(manifest):
    if (not isinstance(manifest, dict) or type(manifest.get("schema")) is not int
            or manifest["schema"] not in (1, 2)):
        raise ValueError("invalid backup manifest")
    fields = {"schema", "botId", "files", "sqlSha256"}
    if manifest["schema"] == 2:
        fields.add("filesystem")
    if (set(manifest) not in (fields, fields | {"database"})
            or not isinstance(manifest["botId"], str) or not BOT.fullmatch(manifest["botId"])
            or not isinstance(manifest["sqlSha256"], str) or not HASH.fullmatch(manifest["sqlSha256"])
            or not isinstance(manifest["files"], list) or len(manifest["files"]) > MAX_FILES):
        raise ValueError("invalid backup manifest")
    if ("database" in manifest and (not isinstance(manifest["database"], str)
                                    or not DATABASE.fullmatch(manifest["database"]))):
        raise ValueError("invalid backup database identity")
    seen = set()
    kinds = {}
    total = 0
    for item in manifest["files"]:
        if not isinstance(item, dict) or item.get("type") not in ("file", "dir", "link"):
            raise ValueError("invalid backup entry")
        expected = {"path", "type", "mode"}
        expected |= {"size", "sha256"} if item["type"] == "file" else set()
        expected |= {"target"} if item["type"] == "link" else set()
        if "mtimeNs" in item:
            expected.add("mtimeNs")
        path = safe_path(item.get("path"))
        if (set(item) != expected or path in seen or type(item["mode"]) is not int
                or not 0 <= item["mode"] <= 0o777):
            raise ValueError("invalid or duplicate backup entry")
        if "mtimeNs" in item and (type(item["mtimeNs"]) is not int
                                 or not 0 <= item["mtimeNs"] <= 9223372036854775807):
            raise ValueError("invalid backup modification time")
        seen.add(path)
        kinds[path] = item["type"]
        if item["type"] == "file":
            if (type(item["size"]) is not int or not 0 <= item["size"] <= MAX_FILE
                    or not isinstance(item["sha256"], str) or not HASH.fullmatch(item["sha256"])):
                raise ValueError("invalid backup file metadata")
            total += item["size"]
        if item["type"] == "link":
            safe_link(path, item["target"])
    if total > MAX_TOTAL:
        raise ValueError("backup exceeds uncompressed size limit")
    for path in seen:
        parent = posixpath.dirname(path)
        while parent:
            if kinds.get(parent) != "dir":
                raise ValueError("backup entry has a missing or non-directory parent")
            parent = posixpath.dirname(parent)
    if manifest["schema"] == 2:
        metadata.validate(manifest["filesystem"], manifest["files"])
    return manifest


def encode(manifest):
    data = json.dumps(validate(manifest), ensure_ascii=False, separators=(",", ":")).encode()
    if len(data) > MAX_MANIFEST:
        raise ValueError("backup manifest exceeds size limit")
    return data


def digest(path):
    hasher = hashlib.sha256()
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE:
            raise ValueError("SQL snapshot is unsafe or exceeds its size limit")
        count = 0
        while chunk := source.read(1024 * 1024):
            count += len(chunk)
            if count > info.st_size:
                raise ValueError("SQL snapshot grew while scanning")
            hasher.update(chunk)
        after = os.fstat(source.fileno())
        if (count != info.st_size or (after.st_size, after.st_mtime_ns, after.st_ctime_ns, after.st_nlink)
                != (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)):
            raise ValueError("SQL snapshot changed while scanning")
    return hasher.hexdigest()
