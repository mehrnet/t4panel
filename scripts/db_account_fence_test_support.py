"""Shared, synthetic identities for the isolated database-fence rehearsal."""
BOT, PEER = '8863203143', '8973044179'
OPERATION = 'a' * 32


def reject(action, expected=(ValueError, RuntimeError, OSError)):
    try:
        action()
    except expected:
        return
    raise AssertionError('unsafe database account fence was accepted')


def generated(bot, marker='a'):
    return [{'purpose': purpose, 'username': 't4' + bot + suffix + marker * 12, 'password': password * 64}
            for purpose, suffix, password in (('panel', 'p', 'a'), ('runtime', 'r', 'b'))]


def confirm():
    return None
