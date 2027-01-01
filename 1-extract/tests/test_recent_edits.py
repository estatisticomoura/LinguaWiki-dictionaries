import bz2
import contextlib
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
from urllib.error import HTTPError
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recent_edits as R  # noqa: E402

GOOD, BAD = "==Czech==\n# good", "==Czech==\n# haha"
SLAVIC = "\n\n==Slovak==\n# x"


# title, version, author, day, text of the dump, text before, text now (None: the page was deleted), undone?
PAGES = [
    ("spoiled", 11, "<username>Fred</username>", "2026-11-29", BAD, GOOD, GOOD, True),
    ("deleted", 12, "<username>~2026-1-2</username>", "2026-11-30", BAD, None, None, False),
    ("unseen", 13, "<ip>10.0.0.1</ip>", "2026-11-28", BAD, GOOD, BAD, False),
    ("kept", 14, "<username>~2026-1-3</username>", "2026-10-20", BAD, GOOD, BAD, False),
    ("neighbour", 15, "<username>~2026-1-3</username>", "2026-11-28", GOOD + SLAVIC, GOOD, GOOD, True),
    ("restored", 16, "<username>Fred</username>", "2026-11-28", GOOD, BAD, GOOD, True),
    ("old", 17, "<ip>10.0.0.1</ip>", "2020-01-01", BAD, GOOD, GOOD, True),
    ("program", 18, "<username>FredBot</username>", "2026-11-29", GOOD, BAD, GOOD, True),
    ("signed", 19, "<username>Fred</username>", "2026-11-29", GOOD, BAD, GOOD, False),
    ("foreign", 20, "<ip>10.0.0.1</ip>", "2026-11-29", SLAVIC.strip(), SLAVIC, SLAVIC, True),
]


def dump(folder):
    pages = "".join(
        f"<page><title>{title}</title><ns>0</ns><id>{number * 100}</id><revision><id>{number}</id><parentid>{number + 50 if before else 0}</parentid>"
        f"<timestamp>{day}T10:00:00Z</timestamp><contributor>{author}</contributor><text>{escape(text)}</text></revision></page>"
        for title, number, author, day, text, before, _, _ in PAGES)
    path = folder / "dump.xml.bz2"
    path.write_bytes(bz2.compress(f"<mediawiki>{pages}</mediawiki>".encode()))
    return path


def site(edition, **query):
    """Answers like the Wiktionary."""
    texts, tags = {}, {}
    for title, number, _, _, text, before, now, undone in PAGES:
        if now is not None:
            texts[number], tags[number] = text, ["mw-reverted"] if undone else []
            texts[number + 50], tags[number + 50] = before, []
    if "revids" in query:
        return [{"title": "x", "revisions": [{"revid": n, "tags": tags[n], "slots": {"main": {"content": texts[n]}}}]}
                for n in map(int, query["revids"].split("|")) if n in texts]
    return [{"pageid": n, "title": "x", **({"missing": True} if (now := {p[1] * 100: p[6] for p in PAGES}[n]) is None
                                          else {"revisions": [{"slots": {"main": {"content": now}}}]})}
            for n in map(int, query["pageids"].split("|"))]


class RecentEditsTest(unittest.TestCase):
    def test_list(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            with contextlib.redirect_stderr(io.StringIO()):
                numbers = R.run([dump(folder)], "en", "cs", "20261201", 2, folder / "lists", site, io.StringIO())
            rows = list(csv.reader((folder / "lists" / "recent-edits-en.csv").open(encoding="utf-8")))[1:]
            text = (folder / "lists" / "recent-edits-en.jsonl").read_text(encoding="utf-8")
            self.assertEqual({"recent-edits-en.csv", "recent-edits-en.jsonl"}, {x.name for x in (folder / "lists").iterdir()})
        self.assertEqual([["deleted", "undone"], ["spoiled", "undone"], ["unseen", "anonymous"]], [row[:2] for row in rows])
        self.assertEqual((2, 1), (numbers["undone"], numbers["anonymous"]))
        self.assertEqual({"before": "# good", "dump": "# haha", "now": "# good"},
                         {k: v for k, v in json.loads(text.splitlines()[1]).items() if k in ("before", "dump", "now")})
        for person in ("Fred", "10.0.0.1", "~2026"):
            self.assertNotIn(person, text)

    def test_long_answers_and_a_busy_site(self):
        answers = [{"error": {"info": "busy"}}, {"continue": {"rvcontinue": "7"}, "query": {"pages": [1]}}, {"query": {"pages": [2]}}]
        asked = []
        with mock.patch.object(R.base, "fetch_bytes", lambda url, limit: asked.append(url) or json.dumps(answers.pop(0))), \
                mock.patch.object(R.time, "sleep"):
            self.assertEqual([1, 2], R.ask("cs", revids="1|2"))
        self.assertIn("rvcontinue=7", asked[2])
        self.assertNotIn("rvcontinue", asked[1])

    def test_waits_as_long_as_the_site_asks(self):
        limit = HTTPError("https://x", 429, "Too Many Requests", {"Retry-After": "42"}, None)
        with mock.patch.object(R.base, "fetch_bytes", side_effect=[limit, b'{"query": {"pages": [1]}}']), \
                mock.patch.object(R.time, "sleep") as sleep:
            self.assertEqual([1], R.ask("cs", revids="1"))
        self.assertIn(mock.call(43), sleep.mock_calls)
        self.assertIn("https://", R.base.UA)

    def test_section_ends_at_the_same_level(self):
        wanted = R.heading(r"^=\{\{-pt-\}\}=\r?$")
        self.assertEqual("==Verbo==\n# x", R.section("={{-es-}}=\n# y\n={{-pt-}}=\r\n==Verbo==\r\n# x\n\n={{-gl-}}=\n# z", wanted))
        polish = R.heading(R.POLISH["sections"]["pl"])
        self.assertEqual("x", R.section("== kot ({{język polski}}) ==\nx\n== kot ({{język czeski}}) ==\ny", polish))
        self.assertEqual("", R.section(None, polish))


if __name__ == "__main__":
    unittest.main()
