"""One line that stays in place and shows how much is done and how long is left.

    with Bar("Reading pages", total, "pages") as bar:
        for item in items:
            ...
            bar.add(1)

    with Bar("Downloading", size, "MB", scale=1e6, measure=bytes_on_disk):
        download()

Every program that takes more than a minute should use it. `measure` is for work done by other
processes: it is a function that says how much is ready, called every second. Without a total the
line shows only the time. When the output goes to a file, one line is written per minute.
"""
from collections import deque
import os
import shutil
import sys
import threading
import time

from progress_display import duration

WINDOW = 600    # the speed of the last ten minutes says more than that of the first page


def shorten(text, width):
    return text if len(text) <= width else text[:max(0, width - 1)] + "…"


class Bar:
    def __init__(self, label, total=None, unit="", *, scale=1, measure=None, stream=None, clock=time.monotonic):
        self.label, self.total, self.unit, self.scale = label, total, unit, scale
        self.measure, self.clock, self.done = measure, clock, 0
        self.stream = stream or sys.stdout
        self.fixed = self.stream.isatty() and os.environ.get("TERM") != "dumb"
        self.start = self.written = clock()
        self.seen = deque()
        self.guard, self.stop = threading.Lock(), threading.Event()

    def add(self, amount=1):
        with self.guard:
            self.done += amount

    def left(self, now):
        """Seconds left at the speed of the last minutes, or None when it is too soon to say."""
        if not self.seen or self.seen[-1][1] != self.done:
            self.seen.append((now, self.done))
        while len(self.seen) > 2 and self.seen[1][0] < now - WINDOW:
            self.seen.popleft()
        then, before = self.seen[0]
        if not self.total or self.done <= before or now - then < 10:
            return None
        return max(0, self.total - self.done) * (now - then) / (self.done - before)

    def text(self, width=100):
        now = self.clock()
        time_so_far = duration(now - self.start)
        if not self.total:
            return shorten(f"{self.label}  {time_so_far}", width)
        share = min(1, self.done / self.total)
        amount = "/".join(f"{round(min(x, self.total) / self.scale):,}" for x in (self.done, self.total))
        left = self.left(now)
        state = f"done in {time_so_far}" if share == 1 else f"about {duration(left)} left" if left is not None else "estimating"
        percent = "100%" if share == 1 else f"{min(99.9, 100 * share):.1f}%"
        tail = f" {percent}  {amount} {self.unit}  {state}"
        room = min(30, width - len(self.label) - len(tail) - 1)
        if room < 5:    # a narrow window loses the drawing before the numbers
            return shorten(self.label + tail, width)
        solid = int(room * share)
        full, empty = ("█", "░") if "utf" in (getattr(self.stream, "encoding", "") or "").lower() else ("#", "-")
        return f"{self.label} {full * solid}{empty * (room - solid)}{tail}"

    def draw(self, last=False):
        if self.measure:
            try:
                self.done = self.measure()
            except (OSError, ValueError, KeyError):
                pass    # a file was being replaced at that moment
        with self.guard:
            if self.fixed:
                # A line as wide as the window would wrap, and then it could not be drawn again in place.
                line = self.text(shutil.get_terminal_size().columns - 1)
                self.stream.write("\r\x1b[2K" + line + ("\n" if last else ""))
            elif last or self.clock() - self.written >= 60:
                self.written = self.clock()
                self.stream.write(self.text() + "\n")
            self.stream.flush()

    def _run(self):
        while not self.stop.wait(1):
            self.draw()

    def __enter__(self):
        self.draw()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *error):
        self.stop.set()
        self.thread.join()
        self.draw(last=True)
