#!/usr/bin/env python3
"""Validate and translate Linux POSIX ACL xattrs without applying them."""
import struct

VERSION = 2
UNDEFINED = 0xffffffff
USER_OBJ, USER, GROUP_OBJ, GROUP, MASK, OTHER = (1, 2, 4, 8, 16, 32)
RANK = {USER_OBJ: 0, USER: 1, GROUP_OBJ: 2, GROUP: 3, MASK: 4, OTHER: 5}


def read_acl(content):
    if len(content) < 4 or (len(content) - 4) % 8 or struct.unpack_from('<I', content)[0] != VERSION:
        raise ValueError('invalid POSIX ACL header')
    entries = list(struct.iter_unpack('<HHI', content[4:]))
    if not 3 <= len(entries) <= 8191:
        raise ValueError('invalid POSIX ACL length')
    keys, counts = [], {}
    for tag, perms, principal in entries:
        if tag not in RANK or perms & ~7:
            raise ValueError('invalid POSIX ACL entry')
        named = tag in (USER, GROUP)
        if (principal == UNDEFINED) == named:
            raise ValueError('invalid POSIX ACL principal')
        keys.append((RANK[tag], principal if named else 0))
        counts[tag] = counts.get(tag, 0) + 1
    if (keys != sorted(set(keys)) or any(counts.get(tag) != 1 for tag in (USER_OBJ, GROUP_OBJ, OTHER))
            or counts.get(MASK, 0) > 1 or ((counts.get(USER, 0) or counts.get(GROUP, 0)) and counts.get(MASK) != 1)):
        raise ValueError('invalid or duplicate POSIX ACL entries')
    return entries


def translate(content, users, groups, *, mode=None):
    entries = read_acl(content)
    if mode is not None:
        perms = {tag: permission for tag, permission, _principal in entries if tag not in (USER, GROUP)}
        if (perms[USER_OBJ] != (mode >> 6) & 7 or perms.get(MASK, perms[GROUP_OBJ]) != (mode >> 3) & 7
                or perms[OTHER] != mode & 7):
            raise ValueError('POSIX ACL does not match the recorded mode')
    mapped = []
    for tag, permission, principal in entries:
        table = users if tag == USER else groups if tag == GROUP else None
        if table is not None:
            if principal not in table:
                raise ValueError('POSIX ACL principal has no target mapping')
            principal = table[principal]
        mapped.append((tag, permission, principal))
    mapped.sort(key=lambda entry: (RANK[entry[0]], entry[2] if entry[0] in (USER, GROUP) else 0))
    keys = [(tag, principal) for tag, _permission, principal in mapped]
    if len(keys) != len(set(keys)):
        raise ValueError('POSIX ACL principals collide after mapping')
    return struct.pack('<I', VERSION) + b''.join(struct.pack('<HHI', *entry) for entry in mapped)


def collapse_access(content, owner_uid, owner_gid, users, groups, merged_users, merged_groups):
    entries = read_acl(content)
    base = {tag: permission for tag, permission, _principal in entries if tag not in (USER, GROUP)}
    mask = base.get(MASK, 7)
    kept = []
    for tag, permission, principal in entries:
        if tag == USER and users.get(principal) in merged_users:
            if (users[principal] != users[owner_uid]
                    or (principal != owner_uid and permission & mask != base[USER_OBJ])):
                raise ValueError('merged user ACL permissions cannot be preserved')
            continue
        if tag == GROUP and groups.get(principal) in merged_groups:
            if (groups[principal] != groups[owner_gid]
                    or permission & mask != base[GROUP_OBJ] & mask):
                raise ValueError('merged group ACL permissions cannot be preserved')
            continue
        kept.append((tag, permission, principal))
    return struct.pack('<I', VERSION) + b''.join(struct.pack('<HHI', *entry) for entry in kept)
