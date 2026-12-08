#!/usr/bin/env python3
"""Create and verify one narrowly scoped MariaDB account, without logging secrets."""
import hashlib
import os
import resource
import subprocess
import tempfile


def command(socket, sql, *, user=None, password=None):
    descriptor = None
    args = ['/usr/bin/mariadb']
    try:
        if user is None:
            args.append('--no-defaults')
            args.append('--user=root')
        else:
            descriptor = os.memfd_create('t4panel-database-client', os.MFD_CLOEXEC)
            os.fchmod(descriptor, 0o600)
            os.write(descriptor, f'[client]\nuser={user}\npassword={password}\n'.encode())
            os.lseek(descriptor, 0, os.SEEK_SET)
            args.append(f'--defaults-file=/proc/self/fd/{descriptor}')
        args += ['--protocol=SOCKET', '--socket', str(socket), '--batch', '--raw', '--skip-column-names']
        def limit_output():
            resource.setrlimit(resource.RLIMIT_FSIZE, (131072, 131072))
        with tempfile.TemporaryFile() as output:
            result = subprocess.run(args, input=sql.encode(), stdout=output, stderr=subprocess.DEVNULL,
                                    pass_fds=(() if descriptor is None else (descriptor,)), timeout=15,
                                    preexec_fn=limit_output, check=False,
                                    env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
            if result.returncode or output.tell() >= 131072:
                raise RuntimeError('database account operation failed')
            output.seek(0)
            return output.read().decode('utf-8').splitlines()
    finally:
        if descriptor is not None:
            os.close(descriptor)


def exists(socket, database):
    statement = ("SELECT COUNT(*) FROM information_schema.SCHEMATA "
                 f"WHERE BINARY SCHEMA_NAME = '{database}';")
    return command(socket, statement) == ['1']


def create(socket, database, user, password):
    escaped = database.replace('_', '\\_')
    first = hashlib.sha1(password.encode()).digest()
    native_hash = '*' + hashlib.sha1(first).hexdigest().upper()
    command(socket, f"CREATE USER '{user}'@'localhost' IDENTIFIED BY PASSWORD '{native_hash}';")
    command(socket, f"GRANT ALL PRIVILEGES ON `{escaped}`.* TO '{user}'@'localhost';")


def verify(socket, database, user, password):
    statement = (f"SELECT CURRENT_USER() = '{user}@localhost', "
                 "CURRENT_ROLE() IS NULL OR CURRENT_ROLE() = 'NONE';")
    identity = command(socket, statement, user=user, password=password)
    if identity != ['1\t1']:
        raise ValueError('unexpected database account identity or role')
    grants = command(socket, 'SHOW GRANTS;', user=user, password=password)
    recipient = f'`{user}`@`localhost`'
    usage = f'GRANT USAGE ON *.* TO {recipient}'
    database_scope = database.replace('_', '\\_')
    scoped = f'GRANT ALL PRIVILEGES ON `{database_scope}`.* TO {recipient}'
    if (len(grants) != 2 or scoped not in grants
            or sum(row == usage or row.startswith(usage + ' IDENTIFIED ') for row in grants) != 1):
        raise ValueError('fresh database account grants are not isolated')
