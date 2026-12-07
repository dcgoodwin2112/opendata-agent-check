"""Server-sent event framing for an MCP answer. Bounded; no I/O.

Only what the client needs: the `data` of each dispatched event. Comments,
`event`, `id` and `retry` fields are dropped.
"""


class EventTooLarge(Exception):
    pass


class Parser:
    def __init__(self, max_event: int):
        self._max = max_event
        self._line = bytearray()
        self._data = None  # the open event's data lines; None when it has none
        self._size = 0
        self._skip_lf = False  # the last read ended in CR: an LF that follows belongs to it

    def feed(self, chunk: bytes):
        """Yield the data of each event `chunk` completes. An event with no data
        field yields nothing; an event left open at the end of the stream is never
        yielded."""
        for byte in chunk:
            if self._skip_lf:
                self._skip_lf = False
                if byte == 0x0A:
                    continue
            if byte == 0x0D or byte == 0x0A:
                self._skip_lf = byte == 0x0D
                line, self._line = bytes(self._line), bytearray()
                if line:
                    self._field(line)
                elif self._data is not None:
                    data, self._data, self._size = b"\n".join(self._data), None, 0
                    yield data
            else:
                self._line.append(byte)
                if len(self._line) > self._max + 16:
                    raise EventTooLarge()

    def _field(self, line: bytes) -> None:
        name, _, value = line.partition(b":")
        if name != b"data":
            return  # a comment (empty name) or a field this client does not use
        if value.startswith(b" "):
            value = value[1:]
        self._data = [] if self._data is None else self._data
        self._data.append(value)
        self._size += len(value) + 1
        if self._size - 1 > self._max:
            raise EventTooLarge()
