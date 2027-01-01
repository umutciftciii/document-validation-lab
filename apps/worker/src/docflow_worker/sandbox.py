"""Belgeyi açan süreci kapatır: dosya açamaz, ağa çıkamaz, başka sürece dokunamaz.

Çağrıdan sonra çekirdek yalnızca aşağıdaki sistem çağrılarını kabul eder (seccomp), kalanı EPERM
döner; geri alınamaz. Kitaplıklar ve modeller önceden yüklenir, belge ancak sonra okunur. Girdi ve
çıktı, sürece açık olarak verilen iki dosyadır. Filtre kurulamazsa süreç belgeyi açmadan ölür.
"""

from __future__ import annotations

import ctypes
import os
import platform
import struct
import sys

# Çağrının numarası: (x86_64, aarch64).
CALLS: dict[str, tuple[int, int]] = {
    # Açık dosyalar
    "read": (0, 63),
    "write": (1, 64),
    "close": (3, 57),
    "fstat": (5, 80),
    "lseek": (8, 62),
    "pread64": (17, 67),
    "readv": (19, 65),
    "writev": (20, 66),
    # Bellek
    "mmap": (9, 222),
    "mprotect": (10, 226),
    "munmap": (11, 215),
    "brk": (12, 214),
    "mremap": (25, 216),
    "madvise": (28, 233),
    # İş parçacıkları ve zaman
    "sched_yield": (24, 124),
    "nanosleep": (35, 101),
    "gettid": (186, 178),
    "futex": (202, 98),
    "sched_getaffinity": (204, 123),
    "clock_gettime": (228, 113),
    "clock_nanosleep": (230, 115),
    "getcpu": (309, 168),
    "getrandom": (318, 278),
    # Sinyal işleyicileri (sinyal göndermek değil) ve çıkış
    "rt_sigaction": (13, 134),
    "rt_sigprocmask": (14, 135),
    "rt_sigreturn": (15, 139),
    "sigaltstack": (131, 132),
    "getpid": (39, 172),
    "exit": (60, 93),
    "exit_group": (231, 94),
}
# Makine → (CALLS sütunu, denetim mimarisi, seccomp çağrısının numarası)
MACHINES = {"x86_64": (0, 0xC000003E, 317), "aarch64": (1, 0xC00000B7, 277)}

PR_SET_NO_NEW_PRIVS = 38
SECCOMP_SET_MODE_FILTER = 1
SECCOMP_FILTER_FLAG_TSYNC = 1  # açılmış iş parçacıklarına da uygulanır
ALLOW = 0x7FFF0000
KILL_PROCESS = 0x80000000
REFUSE = 0x00050000 | 1  # EPERM
LOAD, JUMP_IF_EQUAL, RETURN = 0x20, 0x15, 0x06  # BPF


class _Program(ctypes.Structure):
    _fields_ = (("length", ctypes.c_ushort), ("filter", ctypes.c_char_p))


def _step(code: int, value: int, if_true: int = 0, if_false: int = 0) -> bytes:
    return struct.pack("=HBBI", code, if_true, if_false, value)


def _filter(machine: str) -> bytes:
    column, architecture, _ = MACHINES[machine]
    allowed = [numbers[column] for numbers in CALLS.values()]
    steps = [
        _step(LOAD, 4),  # mimari: aynı numara başka mimaride başka çağrıdır
        _step(JUMP_IF_EQUAL, architecture, if_true=1),
        _step(RETURN, KILL_PROCESS),
        _step(LOAD, 0),  # çağrı numarası
    ]
    for number in allowed:
        steps += [_step(JUMP_IF_EQUAL, number, if_false=1), _step(RETURN, ALLOW)]
    return b"".join([*steps, _step(RETURN, REFUSE)])


def seal() -> None:
    machine = platform.machine()
    if sys.platform != "linux" or machine not in MACHINES:
        raise RuntimeError(f"yalıtım bu makinede kurulamaz: {sys.platform} {machine}")
    code = _filter(machine)
    program = _Program(len(code) // 8, code)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "no_new_privs")
    _, _, seccomp = MACHINES[machine]
    result = libc.syscall(
        ctypes.c_long(seccomp),
        ctypes.c_ulong(SECCOMP_SET_MODE_FILTER),
        ctypes.c_ulong(SECCOMP_FILTER_FLAG_TSYNC),
        ctypes.byref(program),
    )
    # TSYNC bir iş parçacığında başarısızsa onun numarasını döner.
    if result != 0:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()), "seccomp")
