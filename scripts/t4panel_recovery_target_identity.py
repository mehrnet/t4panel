#!/usr/bin/env python3
"""Observe dedicated tenant identities before a mapped recovery is deployed."""
import base64
import grp
import pwd

import t4panel_recovery_identity_acl as acl
import t4panel_recovery_identity_map as identity

APPROVED = frozenset(('8863203143', '8973044179'))
SERVICES = ('t4panel-agent', 't4panel-router')
NOLOGIN = frozenset(('/usr/sbin/nologin', '/sbin/nologin', '/bin/false', '/usr/bin/false'))


def unique_user(account, users):
    if account.pw_uid == 0 or any(item.pw_uid == account.pw_uid and item.pw_name != account.pw_name for item in users):
        raise ValueError('target account has a privileged or aliased UID')


def unique_group(group, groups):
    if group.gr_gid == 0 or any(item.gr_gid == group.gr_gid and item.gr_name != group.gr_name for item in groups):
        raise ValueError('target group has a privileged or aliased GID')


def tenant(bot, users, groups):
    if not isinstance(bot, str) or bot not in APPROVED:
        raise ValueError('target identity is limited to the approved test bots')
    name = 't4b' + bot
    account, group = pwd.getpwnam(name), grp.getgrnam(name)
    unique_user(account, users)
    unique_group(group, groups)
    if (account.pw_gid != group.gr_gid or account.pw_dir != '/nonexistent' or account.pw_shell not in NOLOGIN
            or any(item.pw_name != name and item.pw_gid == group.gr_gid for item in users)
            or any(member != name for member in group.gr_mem)
            or any(name in item.gr_mem and item.gr_name != name for item in groups)):
        raise ValueError('target account or group is not dedicated to the bot')
    return account, group


def service_ids(users, groups):
    allowed_users, allowed_groups = set(), set()
    for name in SERVICES:
        try:
            account = pwd.getpwnam(name)
        except KeyError:
            pass
        else:
            unique_user(account, users)
            if account.pw_shell not in NOLOGIN:
                raise ValueError('target service account has an interactive shell')
            allowed_users.add(account.pw_uid)
        try:
            group = grp.getgrnam(name)
        except KeyError:
            pass
        else:
            unique_group(group, groups)
            if (any(item.pw_name != name and item.pw_gid == group.gr_gid for item in users)
                    or any(member != name for member in group.gr_mem)):
                raise ValueError('target service group is shared with another account')
            allowed_groups.add(group.gr_gid)
    return allowed_users, allowed_groups


def check_acl(item, allowed_users, allowed_groups):
    for name, value in item['xattrs']:
        raw_name = base64.b64decode(name)
        if raw_name not in (identity.ACCESS, identity.DEFAULT):
            continue
        for tag, _permission, principal in acl.read_acl(base64.b64decode(value)):
            if ((tag == acl.USER and principal not in allowed_users)
                    or (tag == acl.GROUP and principal not in allowed_groups)):
                raise ValueError('ACL refers to an unrelated target account or group')


def check_plan(bot, manifest, document):
    users, groups = pwd.getpwall(), grp.getgrall()
    account, group = tenant(bot, users, groups)
    service_users, service_groups = service_ids(users, groups)
    user_map, group_map = identity.mapping(document)
    allowed_users = service_users | {account.pw_uid}
    allowed_groups = service_groups | {group.gr_gid}
    if not set(user_map.values()) <= allowed_users or not set(group_map.values()) <= allowed_groups:
        raise ValueError('mapping refers to an unrelated target account or group')
    translated = identity.plan(manifest, document)
    for item in (translated['root'], *translated['entries']):
        if (item['uid'], item['gid']) != (account.pw_uid, group.gr_gid):
            raise ValueError('mapped worktree entry is not owned by the tenant')
        check_acl(item, allowed_users, allowed_groups)
    current, current_group = pwd.getpwnam(account.pw_name), grp.getgrnam(group.gr_name)
    if current != account or current_group != group:
        raise ValueError('target identity changed while checking')
    return {'botId': bot, 'tenantIdentityObserved': True, 'entries': len(translated['entries']),
            'serviceStateVerified': False, 'safeToActivate': False}
