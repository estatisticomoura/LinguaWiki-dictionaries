import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / 'inflection'))
from core import Entry, Proposal, SuffixModel, agrees, evaluate, suspects

SLOTS = [('sg', 'nom'), ('sg', 'gen'), ('pl', 'nom')]


def table(*forms):
    return {s: {f} for s, f in zip(SLOTS, forms)}


class CoreTest(unittest.TestCase):
    """The core knows nothing about Polish: these are Latin nouns."""

    def setUp(self):
        self.model = SuffixModel(SLOTS)
        for stem in ('ros', 'puell', 'naut', 'terr', 'port'):
            self.model.add(stem + 'a', 'f', table(stem + 'a', stem + 'ae', stem + 'ae'))

    def test_learns_ending(self):
        self.assertEqual(self.model.guess('silva', 'f', 5, .97, 1), table('silva', 'silvae', 'silvae'))

    def test_silent_without_evidence(self):
        self.assertIsNone(self.model.guess('lupus', 'm', 5, .97, 1))
        self.assertIsNone(self.model.guess('silva', 'f', 6, .97, 1))

    def test_silent_when_words_disagree(self):
        self.model.add('fila', 'f', table('fila', 'filus', 'filora'))
        self.assertIsNone(self.model.guess('silva', 'f', 5, .97, 1))

    def test_known_forms_win(self):
        self.assertFalse(agrees(table('silva', 'silvae', 'silvae'), {('sg', 'gen'): {'silvus'}}))

    def test_reports_typo_and_wrong_cell(self):
        right = table('silva', 'silvae', 'silvae')
        entry = Entry(1, 'silva', 'en', set(), {**right, ('sg', 'gen'): {'slivae'}})
        found = list(suspects([entry], lambda e: Proposal(right, 'test', True), minimum=3))
        self.assertEqual([(x[2], x[3], x[4]) for x in found], [('slivae', 'silvae', 'spelling')])
        result, _ = evaluate([entry], lambda e: Proposal(right, 'test', True), 3)
        self.assertEqual((result['cells'], result['wrong_cells']), (3, 1))


try:
    import polish
except ImportError:
    polish = None


@unittest.skipUnless(polish, 'Morfeusz 2 is not installed')
class PolishTest(unittest.TestCase):
    def entry(self, lemma, *tags, known=None):
        return Entry(1, lemma, 'pl', set(tags), {}, known or {})

    def engine(self, *entries):
        return polish.PolishNouns(entries)

    def test_incorrect_forms_are_dropped(self):
        entry = self.entry('absurdyzm', 'masculine', 'inanimate')
        self.assertEqual(self.engine(entry).direct(entry).table['sg', 'loc'], {'absurdyzmie'})

    def test_expression(self):
        entry = self.entry('fajka wodna', 'feminine')
        forms = self.engine(entry).compose(entry).table
        self.assertEqual(forms['sg', 'gen'], {'fajki wodnej'})
        self.assertEqual(forms['pl', 'inst'], {'fajkami wodnymi'})

    def test_genitive_tail_stays(self):
        entry = self.entry('rozlew krwi', 'masculine', 'inanimate')
        self.assertEqual(self.engine(entry).compose(entry).table['sg', 'inst'], {'rozlewem krwi'})

    def test_apposition_is_refused(self):
        entry = self.entry('niedźwiedziówka kaja', 'feminine')
        self.assertIsNone(self.engine(entry).compose(entry))

    def test_missing_plural_is_not_invented(self):
        known = {('sg', c): {w} for c, w in dict(gen='nieguglania', dat='nieguglaniu', inst='nieguglaniem',
                                                loc='nieguglaniu').items()}
        entry = self.entry('nieguglanie', 'neuter', known=known)
        cells, status, _, generated = self.engine(entry).propose(entry)
        self.assertEqual(status, 'singular only')
        self.assertTrue(generated and all(slot[0] == 'sg' for slot in cells))

    def test_dialect_is_left_alone(self):
        entry = self.entry('kapsko', 'neuter', 'dialectal')
        self.assertEqual(self.engine(entry).propose(entry)[0], {})


if __name__ == '__main__':
    unittest.main()
