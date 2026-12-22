class FakeClock:
    def __init__(self, on_sleep=None):
        self.sleeps = []
        self.on_sleep = on_sleep

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        if self.on_sleep:
            self.on_sleep()
