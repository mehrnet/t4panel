#!/usr/bin/env python3
"""Deny child processes and external I/O for read-only Git status."""
import ctypes
import errno

ALLOW = 0x7FFF0000
DENY = 0x00050000 | errno.EPERM
SYSCALLS = ('clone', 'clone3', 'fork', 'vfork', 'socket', 'connect', 'kill', 'tkill', 'tgkill',
            'pidfd_send_signal', 'ptrace', 'process_vm_readv', 'process_vm_writev')


class ProcessFilter:
    def __init__(self):
        self.lib = ctypes.CDLL('libseccomp.so.2', use_errno=True)
        self.lib.seccomp_init.argtypes, self.lib.seccomp_init.restype = [ctypes.c_uint32], ctypes.c_void_p
        self.lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
        self.lib.seccomp_syscall_resolve_name.restype = ctypes.c_int
        self.lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
        self.lib.seccomp_rule_add.restype = ctypes.c_int
        self.lib.seccomp_load.argtypes, self.lib.seccomp_load.restype = [ctypes.c_void_p], ctypes.c_int
        self.lib.seccomp_release.argtypes = [ctypes.c_void_p]
        self.context = self.lib.seccomp_init(ALLOW)
        if not self.context:
            raise RuntimeError('cannot create Git status sandbox')
        try:
            self.add_rules()
        except BaseException:
            self.close()
            raise

    def add_rules(self):
        for name in SYSCALLS:
            number = self.lib.seccomp_syscall_resolve_name(name.encode('ascii'))
            if number < 0:
                if name in ('clone', 'clone3', 'socket', 'connect'):
                    raise RuntimeError('Git status sandbox lacks a required syscall')
                continue
            if self.lib.seccomp_rule_add(self.context, DENY, number, 0) != 0:
                raise RuntimeError('cannot configure Git status sandbox')

    def apply(self):
        if self.lib.seccomp_load(self.context) != 0:
            raise RuntimeError('cannot activate Git status sandbox')

    def close(self):
        if self.context:
            self.lib.seccomp_release(self.context)
            self.context = None
