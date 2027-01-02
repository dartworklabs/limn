"""Memory that the server is done with goes back to the system, also after months.

glibc serves a large block from pages of its own and returns them when it is freed - until the first time. Then it takes
such sizes for usual, serves them from the heap of the thread, and keeps up to twice that much free at the end of each
heap. A server with many threads has many heaps: every reader who was served the page at the same moment as others left
two megabytes behind, and a server in full use held six times the memory it used."""

import contextlib

# The parameters' numbers in glibc's malloc.h, and the value both have at the start of a program. Setting one ends the
# adjustment of both.
_M_TRIM_THRESHOLD = -1
_M_MMAP_THRESHOLD = -3
_KEPT_BYTES = 128 * 1024


def return_spare_memory() -> None:
    """Hold the C library to returning freed blocks of 128 KiB and more, for the rest of this process. Does nothing where
    the C library has no such setting (macOS, musl) or Python was built without ctypes."""
    with contextlib.suppress(ImportError, OSError, AttributeError):
        import ctypes

        mallopt = ctypes.CDLL(None).mallopt
        mallopt.argtypes, mallopt.restype = [ctypes.c_int, ctypes.c_int], ctypes.c_int
        for parameter in (_M_MMAP_THRESHOLD, _M_TRIM_THRESHOLD):
            mallopt(parameter, _KEPT_BYTES)
