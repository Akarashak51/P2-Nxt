"""Size formatting. RAM is binary (as sold), disks are decimal (as sold)."""

from __future__ import annotations

import re
from typing import Optional

GIB = 1024 ** 3


def _trim(value: float) -> str:
    return f"{value:.1f}".removesuffix(".0")


def ram(num_bytes: int) -> str:
    if num_bytes >= 1024 * GIB:
        return f"{_trim(num_bytes / (1024 * GIB))} TB"
    if num_bytes >= GIB:
        return f"{_trim(num_bytes / GIB)} GB"
    return f"{_trim(num_bytes / 1024 ** 2)} MB"


def disk(num_bytes: int) -> str:
    if num_bytes >= 10 ** 12:
        return f"{_trim(num_bytes / 10 ** 12)} TB"
    if num_bytes >= 10 ** 9:
        return f"{_trim(num_bytes / 10 ** 9)} GB"
    return f"{_trim(num_bytes / 10 ** 6)} MB"


_SIZE = re.compile(r"^\s*(\d+)\s*(bytes|kB|KB|MB|GB|TB)\b")
_FACTOR = {"bytes": 1, "kB": 1024, "KB": 1024, "MB": 1024 ** 2, "GB": GIB, "TB": 1024 * GIB}


def parse_size(text: str) -> Optional[int]:
    """'16 GB' / '8192 MB' -> bytes; None for 'No Module Installed', 'Unknown'."""
    match = _SIZE.match(text or "")
    return int(match.group(1)) * _FACTOR[match.group(2)] if match else None
