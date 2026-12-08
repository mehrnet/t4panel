#!/usr/bin/env python3
"""Construct, but do not publish, a pilot PHP credential replacement."""
import hashlib
import re

from t4panel_pilot_php_config import BOT, MAX_BYTES


def literal(content, span):
    if (not isinstance(span, dict) or set(span) != {'start', 'end'}
            or type(span['start']) is not int or type(span['end']) is not int
            or not 0 <= span['start'] < span['end'] <= len(content)):
        raise ValueError('invalid PHP credential span')
    value = content[span['start']:span['end']]
    if (len(value) < 3 or value[:1] not in (b"'", b'"') or value[-1:] != value[:1]
            or not re.fullmatch(rb'[A-Za-z0-9_.:-]+', value[1:-1])):
        raise ValueError('unsupported PHP credential literal')
    return value[:1]


def render(content, inspection, record):
    if (not isinstance(content, bytes) or not 0 < len(content) <= MAX_BYTES
            or not isinstance(inspection, dict) or inspection.get('sha256') != hashlib.sha256(content).hexdigest()
            or not isinstance(record, dict) or record.get('botId') != BOT or record.get('purpose') != 'runtime'):
        raise ValueError('pilot config or runtime credential does not match')
    username, password = record.get('username'), record.get('password')
    if (not isinstance(username, str) or not re.fullmatch(rf't4{BOT}r[0-9a-f]{{12}}', username)
            or not isinstance(password, str) or not re.fullmatch(r'[0-9a-f]{64}', password)):
        raise ValueError('invalid prepared runtime credential')
    fields = inspection.get('fields')
    if not isinstance(fields, dict):
        raise ValueError('missing PHP credential spans')
    replacements = []
    for field, value in (('$usernamedb', username), ('$passworddb', password)):
        span = fields.get(field)
        quote = literal(content, span)
        replacements.append((span['start'], span['end'], quote + value.encode('ascii') + quote))
    replacements.sort(reverse=True)
    if replacements[1][1] > replacements[0][0]:
        raise ValueError('overlapping PHP credential spans')
    result = content
    for start, end, value in replacements:
        result = result[:start] + value + result[end:]
    if len(result) > MAX_BYTES:
        raise ValueError('rendered pilot config is too large')
    return result
