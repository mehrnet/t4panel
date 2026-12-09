#!/usr/bin/env python3
"""Validate bounded, unapplied source filesystem metadata in a backup."""
import base64
import binascii

MAX_ATTRIBUTES = 128
MAX_NAME = 255
MAX_VALUE = 65536
MAX_TOTAL = 16 * 1024 * 1024


def decoded(value, limit):
    if not isinstance(value, str) or len(value) > ((limit + 2) // 3) * 4:
        raise ValueError('invalid backup extended attribute')
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError('invalid backup extended attribute') from error
    if len(data) > limit or base64.b64encode(data).decode('ascii') != value:
        raise ValueError('invalid backup extended attribute')
    return data


def attributes(value):
    if not isinstance(value, list) or len(value) > MAX_ATTRIBUTES:
        raise ValueError('invalid backup extended attributes')
    previous, total = None, 0
    for pair in value:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError('invalid backup extended attribute')
        name, content = decoded(pair[0], MAX_NAME), decoded(pair[1], MAX_VALUE)
        if not name or b'\x00' in name or (previous is not None and name <= previous):
            raise ValueError('invalid or duplicate backup extended attribute name')
        previous = name
        total += len(name) + len(content)
    return total


def entry(value, *, root=False):
    fields = {'uid', 'gid', 'mode', 'mtimeNs', 'xattrs'} | (set() if root else {'path'})
    if (not isinstance(value, dict) or set(value) != fields
            or any(type(value[field]) is not int or not 0 <= value[field] < 2**32 - 1 for field in ('uid', 'gid'))
            or type(value['mode']) is not int or not 0 <= value['mode'] <= 0o7777
            or type(value['mtimeNs']) is not int or not 0 <= value['mtimeNs'] <= 2**63 - 1):
        raise ValueError('invalid backup ownership metadata')
    return attributes(value['xattrs'])


def validate(value, files):
    if not isinstance(value, dict) or set(value) != {'root', 'entries'} or not isinstance(value['entries'], list):
        raise ValueError('invalid backup filesystem metadata')
    if len(value['entries']) != len(files):
        raise ValueError('incomplete backup filesystem metadata')
    total = entry(value['root'], root=True)
    for item, file in zip(value['entries'], files):
        total += entry(item)
        if (item['path'] != file['path'] or item['mode'] & 0o777 != file['mode']
                or ('mtimeNs' in file and item['mtimeNs'] != file['mtimeNs'])):
            raise ValueError('filesystem metadata does not match the backup entries')
        if total > MAX_TOTAL:
            raise ValueError('backup extended attributes exceed the size limit')
    if total > MAX_TOTAL:
        raise ValueError('backup extended attributes exceed the size limit')
    return value
