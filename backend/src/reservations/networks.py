"""The data-center networks the odd-behaviour check reads (3.8, ticket 12-09): a file shipped in the
image (`data_centers/`, its source and licences in `NOTICE.md`), so no outside call is made while a
Buyer waits.

About 54,000 ranges are merged once per process into sorted, non-overlapping integer intervals;
a lookup is one binary search (under a microsecond, measured 28 Nov). The lines are parsed with
`socket.inet_pton` rather than `ipaddress` objects: both give the same merged intervals, and the
first loads both files in about 0.2 s where the second took 1.4 s.
"""

import bisect
import functools
import ipaddress
import socket
from collections.abc import Iterable
from pathlib import Path

FOLDER = Path(__file__).parent / "data_centers"
_BITS = {socket.AF_INET: 32, socket.AF_INET6: 128}


class _Intervals:
    """Merged intervals of one address family: `starts[i]` to `ends[i]`, both inside."""

    def __init__(self, spans: list[tuple[int, int]]) -> None:
        self.starts: list[int] = []
        self.ends: list[int] = []
        for start, end in sorted(spans):
            if self.ends and start <= self.ends[-1] + 1:
                self.ends[-1] = max(self.ends[-1], end)
            else:
                self.starts.append(start)
                self.ends.append(end)

    def __contains__(self, number: int) -> bool:
        i = bisect.bisect_right(self.starts, number) - 1
        return i >= 0 and number <= self.ends[i]


def _span(line: str) -> tuple[int, tuple[int, int]]:
    """The family and the first and last address of one `<address>/<length>` line."""
    address, slash, length = line.partition("/")
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    try:
        number = int.from_bytes(socket.inet_pton(family, address))
        size = 1 << (_BITS[family] - int(length))
    except OSError, ValueError:
        raise ValueError(f"not a network: {line!r}") from None
    if not slash or size < 1:
        raise ValueError(f"not a network: {line!r}")
    start = number & ~(size - 1)
    return family, (start, start + size - 1)


class DataCenters:
    """Whether an address is in one of the listed networks, IPv4 or IPv6."""

    def __init__(self, lines: Iterable[str]) -> None:
        spans: dict[int, list[tuple[int, int]]] = {socket.AF_INET: [], socket.AF_INET6: []}
        for line in lines:
            if text := line.strip():
                family, span = _span(text)
                spans[family].append(span)
        self._v4 = _Intervals(spans[socket.AF_INET])
        self._v6 = _Intervals(spans[socket.AF_INET6])

    def __contains__(self, address: str | None) -> bool:
        """`address` is the client IP the middleware checked (05-02), or None without one. An
        IPv4 address in its IPv6 form (`::ffff:a.b.c.d`) is looked up as IPv4."""
        if address is None:
            return False
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        return int(ip) in (self._v4 if isinstance(ip, ipaddress.IPv4Address) else self._v6)


@functools.cache
def shipped() -> DataCenters:
    """The image's list, read once per process; a line that is not a network stops the start."""
    lines: list[str] = []
    for name in ("ipv4.txt", "ipv6.txt"):
        lines.extend((FOLDER / name).read_text().splitlines())
    return DataCenters(lines)
