"""Hand off completed IMPT evidence to the VLT writer without I/O on the serial thread."""

from collections import deque


class Tail:
    """The link may still inspect the two commands bordering an interrupted read."""

    def __init__(self, initial=()):
        self._last = deque(initial, maxlen=2)
        self._count = len(initial)

    def __len__(self):
        return self._count

    def append(self, row):
        self._last.append(row)
        self._count += 1

    def __getitem__(self, index):
        if index not in (-1, -2):
            raise IndexError(index)
        return self._last[index]


class Lane(Tail):
    def __init__(self, initial=()):
        super().__init__(initial)
        self._queue = deque(initial)
        self._sent = 0

    def append(self, row):
        self._queue.append(row)
        super().append(row)

    def take(self, end):
        while self._sent < end:
            self._sent += 1
            yield self._queue.popleft()


class Feed(Lane):
    """One producer and one writer. A checkpoint never splits a stored window
    from the numeric point and ADC bytes that belong to it.
    """

    def __init__(self, link, tracker):
        super().__init__()
        self.steps = Lane(link.steps)
        link.steps = link.trace["steps"] = self.steps
        self.changes = Lane()
        if tracker is not None:
            tracker.changes = self.changes
        self.lanes = (self.steps, self, self.changes)
        self._marks = deque()
        self._stored = 0

    def append(self, row):
        super().append(row)
        self._stored += int(row["stored"])
        self._marks.append((self._stored, tuple(map(len, self.lanes))))

    def ready(self, count):
        return bool(self._marks and self._marks[0][0] <= count)

    def take_batch(self, count, *, final):
        end = None
        while self.ready(count):
            _, end = self._marks.popleft()
        if final:
            end = tuple(map(len, self.lanes))
        if end is not None:
            return [lane.take(n) for lane, n in zip(self.lanes, end, strict=True)]
        return None
