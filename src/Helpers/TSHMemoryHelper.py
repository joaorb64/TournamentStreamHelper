"""Keeps glibc from holding on to memory the program no longer uses.

Only does something on Linux with glibc; elsewhere these are no-ops.
"""
import ctypes
import sys

try:
    _libc = ctypes.CDLL("libc.so.6") if sys.platform.startswith("linux") else None
except OSError:
    _libc = None

_M_ARENA_MAX = -8


def limit_arenas():
    """glibc gives busy threads their own heap arenas, and the image loading
    threads leave hundreds of MB stranded in them. Call before starting threads."""
    if _libc is not None:
        _libc.mallopt(_M_ARENA_MAX, 2)


def trim():
    """Returns freed memory to the system."""
    if _libc is not None:
        _libc.malloc_trim(0)
