"""Synthetic file fixtures shared by the isolated upgrade rehearsal."""
import json
import os


def prepare(trees, bot, identity):
    tree = trees / bot
    editable = tree / 'editable.txt'
    editable.write_text('before')
    os.chown(tree, identity.pw_uid, identity.pw_gid)
    os.chown(editable, identity.pw_uid, identity.pw_gid)
    stage = trees / '.t4panel-agent-staging'
    stage.mkdir(mode=0o700)
    os.chown(stage, identity.pw_uid, identity.pw_gid)


def save(base, expected, replacement, call, session, bot, peer):
    path = f'/v1/files/{bot}/editable.txt'
    body = {'expected': expected, 'text': replacement}
    status, _, _ = call(base, 'PUT', path, session(bot), body)
    assert status == 200
    status, value, _ = call(base, 'GET', path, session(bot))
    assert status == 200 and json.loads(value)['text'] == replacement
    assert call(base, 'PUT', path, session(peer), body)[0] == 401
