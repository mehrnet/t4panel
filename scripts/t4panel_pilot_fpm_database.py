#!/usr/bin/env python3
"""Read-only connection probe for the static test pilot's FPM pool."""
import json
import os
from pathlib import Path
import re
import secrets

from t4panel_database_registry_writer import directory as protected_directory
from t4panel_pilot_fastcgi import call
import t4panel_pilot_opcache as files

BOT = '8863203143'


def source(nonce):
    if not re.fullmatch(r'[0-9a-f]{32}', nonce):
        raise ValueError('invalid probe nonce')
    return ("<?php ini_set('display_errors','0'); error_reporting(0); "
            "try { mysqli_report(MYSQLI_REPORT_ERROR | MYSQLI_REPORT_STRICT); "
            "$v=json_decode(file_get_contents('php://input'),true,8,JSON_THROW_ON_ERROR); "
            "if (!is_array($v) || count($v)!==4) throw new Exception(); "
            "$db=mysqli_init(); $db->options(MYSQLI_OPT_CONNECT_TIMEOUT,2); "
            "$db->real_connect('localhost',$v['username'],$v['password'],$v['database'],0,$v['socket']); "
            "$r=$db->query('SELECT DATABASE(), CURRENT_USER()')->fetch_row(); "
            "if ($r!==[$v['database'],$v['username'].'@localhost']) throw new Exception(); "
            "$ok=true; } catch (Throwable $e) { $ok=false; } "
            f"echo json_encode(['nonce'=>'{nonce}','ok'=>$ok]);").encode()


def payload(record):
    fields = ('username', 'password', 'database', 'socket')
    if not isinstance(record, dict) or any(not isinstance(record.get(key), str) for key in fields):
        raise ValueError('invalid database credential')
    body = json.dumps({key: record[key] for key in fields}, separators=(',', ':')).encode()
    if not 0 < len(body) <= 8192:
        raise ValueError('invalid database credential')
    return body


def validate(content, nonce):
    result = json.loads(content)
    if (not isinstance(result, dict) or set(result) != {'nonce', 'ok'}
            or result['nonce'] != nonce or result['ok'] is not True):
        raise RuntimeError('FPM database connection was not confirmed')


def probe(runtime, target, uid, gid, record, verify, verify_script=lambda _path: None):
    """The caller must validate the credential and runtime identity separately."""
    runtime, target = Path(runtime), Path(target)
    nonce, body = secrets.token_hex(16), payload(record)
    expected = files.inspect(runtime, target, uid)
    directory = protected_directory(runtime.parent, 0)
    directory_info = os.fstat(directory)
    descriptor, created = None, None
    name = '.t4panel-db-probe-' + secrets.token_hex(16) + '.php'
    try:
        verify()
        parent = runtime.parent.lstat()
        if (parent.st_dev, parent.st_ino) != (directory_info.st_dev, directory_info.st_ino):
            raise RuntimeError('FPM probe directory changed')
        descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                             0o600, dir_fd=directory)
        created = os.fstat(descriptor)
        os.fchown(descriptor, 0, gid)
        os.fchmod(descriptor, 0o640)
        with os.fdopen(descriptor, 'wb', closefd=False) as output:
            output.write(source(nonce))
            output.flush()
            os.fsync(descriptor)
        created = os.fstat(descriptor)
        verify()
        path = runtime.parent / name
        verify_script(path)
        content = call(runtime / 'web.sock', path, body)
        verify_script(path)
        current = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if files.stamp(current) != files.stamp(created):
            raise RuntimeError('temporary FPM probe changed')
        verify()
        files.unchanged(runtime, target, expected, uid)
        validate(content, nonce)
        return {'botId': BOT, 'connected': True, 'runtimeChanged': False}
    finally:
        try:
            if descriptor is not None:
                os.close(descriptor)
            files.cleanup(directory, name, created)
        finally:
            os.close(directory)
