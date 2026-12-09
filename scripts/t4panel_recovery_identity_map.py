#!/usr/bin/env python3
"""Build an explicit, non-activating mapping for saved bot filesystem access."""
import base64
from collections import Counter
import grp
import json
import os
import pwd
import re

import t4panel_backup_manifest as spec
import t4panel_backup_metadata_validate as metadata
import t4panel_recovery_identity_acl as acl
from t4panel_legacy_transfer_credentials import open_credential, signature
from t4panel_webhook_config import unique_fields

ID = re.compile(r'(0|[1-9][0-9]{0,9})\Z', re.ASCII)
ACCESS = b'system.posix_acl_access'
DEFAULT = b'system.posix_acl_default'


def table(value, lookup, *, allow_merge=False):
    if not isinstance(value, dict) or not value or len(value) > 4096:
        raise ValueError('invalid identity mapping table')
    result = {}
    for source, target in value.items():
        if (not isinstance(source, str) or not ID.fullmatch(source) or int(source) >= acl.UNDEFINED
                or type(target) is not int or not 1 <= target < acl.UNDEFINED):
            raise ValueError('invalid identity mapping')
        try:
            lookup(target)
        except KeyError as error:
            raise ValueError('mapped target identity does not exist') from error
        result[int(source)] = target
    if not allow_merge and len(result.values()) != len(set(result.values())):
        raise ValueError('target identities must not collide')
    return result


def mapping(value):
    if (not isinstance(value, dict) or set(value) not in ({'schema', 'users', 'groups'},
                                                          {'schema', 'users', 'groups', 'allowOwnerMerge'})
            or type(value['schema']) is not int or value['schema'] != 1
            or ('allowOwnerMerge' in value and type(value['allowOwnerMerge']) is not bool)):
        raise ValueError('invalid identity mapping document')
    allow = value.get('allowOwnerMerge', False)
    return table(value['users'], pwd.getpwuid, allow_merge=allow), table(value['groups'], grp.getgrgid, allow_merge=allow)


def read_mapping(path):
    fd, before = open_credential(path)
    try:
        if os.fstat(fd).st_size > 128 * 1024:
            raise ValueError('identity mapping is too large')
        data = os.read(fd, 128 * 1024 + 1)
        if len(data) != os.fstat(fd).st_size or signature(os.fstat(fd)) != before:
            raise ValueError('identity mapping changed while reading')
        document = json.loads(data, object_pairs_hook=unique_fields)
        mapping(document)
        return document
    finally:
        os.close(fd)


def reject_merged_acl(value, users, groups, merged_users, merged_groups):
    for tag, _permission, principal in acl.read_acl(value):
        if ((tag == acl.USER and users.get(principal) in merged_users)
                or (tag == acl.GROUP and groups.get(principal) in merged_groups)):
            raise ValueError('a named ACL principal cannot be merged with another identity')


def translate_attributes(item, kind, users, groups, merged_users, merged_groups):
    result = []
    for encoded_name, encoded_value in item['xattrs']:
        name = metadata.decoded(encoded_name, metadata.MAX_NAME)
        value = metadata.decoded(encoded_value, metadata.MAX_VALUE)
        if kind == 'link':
            raise ValueError('symlink extended attributes require manual recovery')
        if name == ACCESS:
            value = acl.collapse_access(value, item['uid'], item['gid'], users, groups,
                                        merged_users, merged_groups)
            value = acl.translate(value, users, groups, mode=item['mode'])
        elif name == DEFAULT and kind == 'dir':
            reject_merged_acl(value, users, groups, merged_users, merged_groups)
            value = acl.translate(value, users, groups)
        elif not name.startswith(b'user.') or len(name) == len(b'user.'):
            raise ValueError('unsupported extended attribute requires manual recovery')
        result.append([encoded_name, base64.b64encode(value).decode('ascii')])
    return result


def translate_entry(item, kind, users, groups, merged_users, merged_groups):
    if item['mode'] & 0o7000:
        raise ValueError('special permission bits require manual recovery')
    if item['uid'] not in users or item['gid'] not in groups:
        raise ValueError('filesystem owner or group has no target mapping')
    return {**item, 'uid': users[item['uid']], 'gid': groups[item['gid']],
            'xattrs': translate_attributes(item, kind, users, groups, merged_users, merged_groups)}


def plan(manifest, document):
    spec.validate(manifest)
    if manifest['schema'] != 2:
        raise ValueError('legacy backups do not contain filesystem identities')
    users, groups = mapping(document)
    merged_users = {target for target, count in Counter(users.values()).items() if count > 1}
    merged_groups = {target for target, count in Counter(groups.values()).items() if count > 1}
    saved = manifest['filesystem']
    root = translate_entry(saved['root'], 'dir', users, groups, merged_users, merged_groups)
    items = [translate_entry(item, file['type'], users, groups, merged_users, merged_groups)
             for item, file in zip(saved['entries'], manifest['files'])]
    return {'root': root, 'entries': items}
