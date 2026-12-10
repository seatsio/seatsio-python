class FakeClock:
    """A clock whose time only moves when the code under test sleeps."""

    def __init__(self, on_sleep=None):
        self.time = 0.0
        self.sleeps = []
        self.on_sleep = on_sleep

    def now(self):
        return self.time

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.time += seconds
        if self.on_sleep:
            self.on_sleep()
