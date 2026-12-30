import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from progress_bar import Bar  # noqa: E402


class Screen(io.StringIO):
    encoding = "utf-8"

    def isatty(self):
        return True


class ProgressBarTest(unittest.TestCase):
    def setUp(self):
        self.now = 0

    def bar(self, *args, **options):
        return Bar(*args, clock=lambda: self.now, **options)

    def test_count_percentage_and_time_left(self):
        bar = self.bar("Reading", 20000, "pages", stream=Screen())
        self.assertIn("estimating", bar.text())
        self.now, bar.done = 100, 5000
        text = bar.text()
        self.assertIn("25.0%  5,000/20,000 pages  about 5min left", text)
        self.assertEqual((7, 23), (text.count("█"), text.count("░")))
        self.now, bar.done = 400, 20000
        self.assertIn("100%  20,000/20,000 pages  done in 7min", bar.text())

    def test_work_done_before_does_not_count_as_speed(self):
        bar = self.bar("Reading", 1000, "pages", stream=Screen())
        bar.done = 500
        bar.text()
        self.now, bar.done = 100, 600
        self.assertEqual(400, bar.left(self.now))

    def test_the_estimate_follows_a_change_of_speed(self):
        bar = self.bar("Reading", 100000, "pages", stream=Screen())
        for self.now in range(0, 3600, 10):
            bar.done += 100
            bar.left(self.now)
        for self.now in range(3600, 5400, 10):
            bar.done += 10
            left = bar.left(self.now)
        self.assertAlmostEqual(100000 - bar.done, left, delta=1500)

    def test_stays_in_one_line_and_never_wraps(self):
        screen = Screen()
        with Bar("Reading a very long name of a step", 10, "pages", stream=screen) as bar:
            for _ in range(10):
                bar.add()
                bar.draw()
        self.assertEqual(1, screen.getvalue().count("\n"))
        for width in range(5, 120):
            self.assertLessEqual(len(bar.text(width)), width)

    def test_plain_output_does_not_repeat_lines(self):
        target = io.StringIO()
        with Bar("Reading", 10, "pages", stream=target, measure=lambda: 10):
            pass
        self.assertEqual(1, target.getvalue().count("\n"))
        self.assertNotIn("\x1b", target.getvalue())


if __name__ == "__main__":
    unittest.main()
