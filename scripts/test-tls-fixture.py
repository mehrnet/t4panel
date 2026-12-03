#!/usr/bin/env python3
"""Disposable mutual-TLS test certificates and loopback TCP connections."""
import hashlib
import socket
import ssl
import subprocess
from threading import Thread


def _openssl(*arguments):
    subprocess.run(['openssl', *map(str, arguments)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def certificates(root):
    ca_key, ca = root / 'ca.key', root / 'ca.pem'
    _openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
             '-subj', '/CN=fixture-ca', '-addext', 'basicConstraints=critical,CA:TRUE',
             '-addext', 'keyUsage=critical,keyCertSign,cRLSign', '-addext', 'subjectKeyIdentifier=hash',
             '-keyout', ca_key, '-out', ca)
    common = ('basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n'
              'subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n')
    for role, extensions in (('server', common + 'subjectAltName=DNS:zone.test\nextendedKeyUsage=serverAuth\n'),
                             ('client', common + 'extendedKeyUsage=clientAuth\n')):
        key, csr, cert, ext = (root / (role + suffix) for suffix in ('.key', '.csr', '.pem', '.ext'))
        ext.write_text(extensions)
        _openssl('req', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=' + role, '-keyout', key, '-out', csr)
        _openssl('x509', '-req', '-in', csr, '-CA', ca, '-CAkey', ca_key, '-CAcreateserial',
                 '-days', '1', '-extfile', ext, '-out', cert)
    server = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile=str(ca))
    server.verify_mode = ssl.CERT_REQUIRED
    server.load_cert_chain(root / 'server.pem', root / 'server.key')
    client = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=str(ca))
    client.load_cert_chain(root / 'client.pem', root / 'client.key')
    pins = [hashlib.sha256(ssl.PEM_cert_to_DER_cert((root / (role + '.pem')).read_text())).hexdigest()
            for role in ('server', 'client')]
    return server, client, pins


def exchange(server, client, sender, receiver):
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(('127.0.0.1', 0))
    listener.listen(1)
    listener.settimeout(10)
    outcomes = []
    def handle():
        try:
            connection, _address = listener.accept()
            connection.settimeout(10)
            with server.wrap_socket(connection, server_side=True) as secure:
                outcomes.append(receiver(secure))
        except Exception as error:
            outcomes.append(error)
    thread = Thread(target=handle, daemon=True)
    thread.start()
    try:
        connection = socket.create_connection(listener.getsockname(), timeout=10)
        with client.wrap_socket(connection, server_hostname='zone.test') as secure:
            result = sender(secure)
    except Exception as error:
        result = error
    finally:
        thread.join(timeout=15)
        listener.close()
    assert not thread.is_alive() and len(outcomes) == 1
    return result, outcomes[0]
