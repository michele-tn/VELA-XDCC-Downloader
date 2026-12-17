"""DCC SEND ACK (port of `DccAck.kt`).

After each block the receiver sends the total bytes received as an unsigned
32-bit big-endian integer. For files over 4 GiB the counter wraps
(modulo 2^32): this is the behaviour expected by bots that accept ACKs
on large files. The real byte counts remain unbounded Python ints (CONTRACTS §2).
"""

from __future__ import annotations

_MASK32 = 0xFFFF_FFFF


def encode(total_bytes: int) -> bytes:
    """Current position → 4 big-endian bytes, modulo 2^32. `ValueError` if negative."""
    if total_bytes < 0:
        raise ValueError("negative received bytes")
    return (total_bytes & _MASK32).to_bytes(4, "big")


def decode(data: bytes) -> int:
    """4 big-endian bytes → unsigned integer. `ValueError` if the length is not 4."""
    if len(data) != 4:
        raise ValueError("a DCC ACK is exactly 4 bytes long")
    return int.from_bytes(data, "big")
