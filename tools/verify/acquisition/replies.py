"""Simulated serial peer. Never opens any port: match complete native steps in order."""


class Replies:
    def __init__(self, steps):
        self.steps = list(steps)
        self.sent = []
        self.rx = bytearray()
        self.timeout = 0.11
        self.phase = 0

    @property
    def in_waiting(self):
        return len(self.rx)

    def write(self, value):
        expected, response = self.steps[0]
        self.sent.append(value)
        if self.phase < 2:
            assert value == expected[self.phase : self.phase + 1]
            self.rx += value
            self.phase += 1
        else:
            assert value == expected[2:], (len(self.sent) // 3, value, expected[2:])
            self.steps.pop(0)
            self.rx += response
            self.phase = 0
        return len(value)

    def read(self, n):
        chunk = bytes(self.rx[:n])
        del self.rx[:n]
        return chunk
