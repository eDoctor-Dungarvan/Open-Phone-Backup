"""Keep the PC awake during a job (plan section 9)."""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


@contextmanager
def keep_awake() -> Iterator[None]:
    """Per-thread on Windows: use it in the worker thread that runs the job."""
    if os.name != "nt":
        yield
        return
    import ctypes

    k32 = ctypes.windll.kernel32
    k32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
    try:
        yield
    finally:
        k32.SetThreadExecutionState(ES_CONTINUOUS)
