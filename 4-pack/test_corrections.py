import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build_pack as compact
import corrections
from corrections import Corrections

HEAD = 'edition,title,pos,tags,source_form,corrected_form,reported\n'


def form(text, *tags):
    return {'form': text, 'tags': list(tags)}


class CorrectionsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)

    def rules(self, *rows, second=''):
        (self.path / 'fixes.csv').write_text(HEAD + ''.join(r + ',\n' for r in rows), encoding='utf8')
        (self.path / 'second-forms.csv').write_text('edition,title,pos,number,case,form\n' + second, encoding='utf8')
        return Corrections(self.path)

    def run_on(self, rules, *forms):
        record = {'forms': list(forms)}
        rules.apply('en', 'garncarnia', 'noun', record)
        return [f['form'] for f in record['forms']], rules.summary()

    def test_acts_only_on_the_wrong_form_in_its_own_cell(self):
        rule = 'en,garncarnia,noun,genitive plural,grancarni,garncarni'
        cell = ('genitive', 'plural')
        self.assertEqual(self.run_on(self.rules(rule), form('grancarni', *cell), form('grancarni', 'dative', 'plural')),
                         (['garncarni', 'grancarni'], {'fixed': 1}))
        self.assertEqual(self.run_on(self.rules(rule), form('garncarni', *cell)), (['garncarni'], {'adopted': 1}))
        self.assertEqual(self.run_on(self.rules(rule), form('garncarń', *cell)), (['garncarń'], {'changed': 1}))
        self.assertEqual(self.rules(rule).summary(), {'entry missing': 1})

    def test_removes_and_adds_forms(self):
        cell = ('genitive', 'plural')
        rules = self.rules('en,garncarnia,noun,genitive plural,xx,', 'en,garncarnia,noun,genitive plural,,garncarń')
        self.assertEqual(self.run_on(rules, form('xx', *cell), form('garncarni', *cell))[0], ['garncarni', 'garncarń'])
        self.assertEqual(self.run_on(rules, form('xx', *cell))[0], ['garncarń'])

    def test_a_shifted_form_is_left_alone_once_the_table_is_right(self):
        # "bym" stood for "robiłbym", and "robiłbym" for "robiłabym".
        cell = ('conditional', 'first-person')
        rows = ['en,garncarnia,noun,conditional first-person,bym,robiłbym',
                'en,garncarnia,noun,conditional first-person,robiłbym,robiłabym']
        self.assertEqual(self.run_on(self.rules(*rows), form('bym', *cell), form('robiłbym', *cell))[0],
                         ['robiłbym', 'robiłabym'])
        self.assertEqual(self.run_on(self.rules(*rows), form('robiłbym', *cell), form('robiłabym', *cell)),
                         (['robiłbym', 'robiłabym'], {'adopted': 2}))

    def test_published_rules_are_well_formed(self):
        rules = Corrections()
        for (edition, _, _), cells in rules.rules.items():
            self.assertIn(edition, ('pl', 'en'))
            for group in cells.values():
                sources = [w for _, w, _ in group if w]
                self.assertEqual(len(sources), len(set(sources)))
                self.assertTrue(all((wrong or right) and wrong != right for _, wrong, right in group))
        for rows in rules.forms.values():
            self.assertTrue(all(n in compact.NUMBERS and c in compact.CASES and f for n, c, f in rows))

    def test_pack_gets_corrected_text_index_and_second_forms(self):
        lemma = {'senses': [{'definition': 'x'}], 'forms': [form('grancarni', 'genitive', 'plural')]}
        page = {'targets': ['garncarnia'], 'analyses': [{'target': 'garncarnia', 'tags': ['genitive', 'plural']}]}
        texts = [json.dumps(x, ensure_ascii=False).encode() for x in (lemma, page, {'senses': []})]
        with sqlite3.connect(self.path / 'source.sqlite') as db:
            db.executescript('''CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);
                CREATE TABLE title(id INTEGER PRIMARY KEY,exact_key TEXT,search_key TEXT);
                CREATE TABLE paradigm(id INTEGER PRIMARY KEY,payload BLOB);
                CREATE TABLE link(record_id INTEGER PRIMARY KEY,paradigm INTEGER,gaps TEXT);
                CREATE TABLE block(id INTEGER PRIMARY KEY,raw_size INTEGER,payload BLOB);
                CREATE TABLE entry(id INTEGER PRIMARY KEY,title_id INTEGER,edition TEXT,ordinal INTEGER,pos TEXT,
                    senses INTEGER,block_id INTEGER,start INTEGER,length INTEGER);
                INSERT INTO meta VALUES('schema','linguawiki.pl-blocks.v1'),('payload_encoding','zlib'),
                    ('token_version','0'),('block_kib','64'),('headword_language','pl');
                INSERT INTO title VALUES(1,'garncarnia','garncarnia'),(2,'grancarni','grancarni'),(3,'kot','kot');''')
            start = 0
            for i, text in enumerate(texts, 1):
                db.execute('INSERT INTO entry VALUES(?,?,?,0,?,?,1,?,?)', (i, i, 'en', 'noun', int(i == 1), start, len(text)))
                start += len(text)
            db.execute('INSERT INTO block VALUES(1,?,?)', (start, zlib.compress(b''.join(texts))))
            db.execute('INSERT INTO paradigm VALUES(1,?)', (zlib.compress(b'[]'),))
        rules = self.rules('en,garncarnia,noun,genitive plural,grancarni,garncarni',
                           second='en,garncarnia,noun,plural,genitive,garncarń\n')
        (self.path / 'fontes.csv').write_text('id,lema,edicao,numero,caso,forma,uso,origem\n', encoding='utf8')
        stats = compact.build(db, self.path / 'out.sqlite',
                              *compact.load_supplement(self.path / 'fontes.csv', None, None), rules)
        db.close()
        self.assertEqual((stats['corrected_entries'], stats['removed_misspellings'], stats['words']), (1, 1, 2))
        out = sqlite3.connect(self.path / 'out.sqlite')
        self.addCleanup(out.close)
        lengths, payload = out.execute('SELECT lengths,payload FROM article').fetchone()
        text = zlib.decompress(payload)
        size = zlib.decompress(lengths)
        first = size[0] & 127 | size[1] << 7 if size[0] > 127 else size[0]
        self.assertEqual(json.loads(text[:first])['forms'], [form('garncarni', 'genitive', 'plural')])
        self.assertTrue(text.endswith(texts[2]))
        self.assertEqual({w for w, in out.execute('SELECT form FROM surface')}, {'garncarni', 'garncarń'})
        extra = json.loads(zlib.decompress(out.execute('SELECT payload FROM extra').fetchone()[0]))
        self.assertEqual(extra, [['garncarń', 8, 'SGJP', 0]])

    def test_report_is_written_only_when_asked_and_starts_with_what_needs_a_look(self):
        folder = self.path / 'xx'
        folder.mkdir()
        (folder / 'fixes.csv').write_text(HEAD + 'en,kot,noun,genitive plural,któw,kotów,\nen,pies,noun,genitive plural,spów,psów,\n'
                                          'en,lis,noun,genitive plural,lsów,lisów,\n', encoding='utf8')
        (folder / 'second-forms.csv').write_text('edition,title,pos,number,case,form\n', encoding='utf8')
        texts = [json.dumps({'forms': [form(word, 'genitive', 'plural')]}).encode() for word in ('któw', 'lisów', 'psom')]
        pack = self.path / 'base.sqlite'
        with contextlib.closing(sqlite3.connect(pack)) as db:
            db.executescript('''CREATE TABLE title(id INTEGER PRIMARY KEY,exact_key TEXT);
                CREATE TABLE entry(id INTEGER PRIMARY KEY,title_id INTEGER,edition TEXT,pos TEXT,senses INTEGER,block_id INTEGER,start INTEGER,length INTEGER);
                CREATE TABLE block(id INTEGER PRIMARY KEY,payload BLOB);
                INSERT INTO title VALUES(1,'kot'),(2,'lis'),(3,'pies');''')
            start = 0
            for i, text in enumerate(texts, 1):
                db.execute("INSERT INTO entry VALUES(?,?,'en','noun',1,1,?,?)", (i, i, start, len(text)))
                start += len(text)
            db.execute('INSERT INTO block VALUES(1,?)', (zlib.compress(b''.join(texts)),))
            db.commit()
        before = corrections.LANGUAGES
        self.addCleanup(setattr, corrections, 'LANGUAGES', before)
        corrections.LANGUAGES = self.path
        screen = io.StringIO()
        with contextlib.chdir(self.path), contextlib.redirect_stdout(screen):
            corrections.main([str(pack), '--language', 'xx'])
            self.assertEqual({'xx', 'base.sqlite'}, {x.name for x in self.path.iterdir()})
            corrections.main([str(pack), '--language', 'xx', '--report', 'report.csv'])
        self.assertIn('"changed": 1', screen.getvalue())
        rows = (self.path / 'report.csv').read_text(encoding='utf8').splitlines()[1:]
        self.assertEqual(['changed', 'adopted', 'fixed'], [row.split(',')[0] for row in rows])


if __name__ == '__main__':
    unittest.main()
