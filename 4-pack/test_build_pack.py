import csv
import json
import sqlite3
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '3-inflect'))
import build_pack as compact
from core import homograph_conflicts


class CompactPackTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)

    def source(self):
        db = sqlite3.connect(self.path / 'source.sqlite')
        self.addCleanup(db.close)
        db.executescript('''CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);
            CREATE TABLE title(id INTEGER PRIMARY KEY,exact_key TEXT,search_key TEXT);
            CREATE TABLE paradigm(id INTEGER PRIMARY KEY,payload BLOB);
            CREATE TABLE link(record_id INTEGER PRIMARY KEY,paradigm INTEGER,gaps TEXT);
            CREATE TABLE block(id INTEGER PRIMARY KEY,raw_size INTEGER,payload BLOB);
            CREATE TABLE entry(id INTEGER PRIMARY KEY,title_id INTEGER,edition TEXT,ordinal INTEGER,pos TEXT,
                senses INTEGER,block_id INTEGER,start INTEGER,length INTEGER);
            INSERT INTO meta VALUES('schema','linguawiki.pl-blocks.v1'),('payload_encoding','zlib'),
                ('token_version','0'),('block_kib','64'),('headword_language','pl'),('generation','g');
            INSERT INTO title VALUES(1,'Żółw','żółw'),(2,'kot','kot');
            INSERT INTO entry VALUES(1,1,'pl',0,'noun',1,1,0,3),(2,2,'en',0,'noun',1,1,3,4),(3,2,'pl',0,'verb',1,2,0,2);
            INSERT INTO link VALUES(2,7,'[["singular","genitive","kota",""]]');''')
        db.execute('INSERT INTO block VALUES(1,7,?),(2,2,?)', (zlib.compress(b'abcdefg'), zlib.compress(b'hi')))
        db.execute('INSERT INTO paradigm VALUES(7,?)', (zlib.compress(b'[]'),))
        return db

    def supplement(self, *rows):
        path = self.path / 'fontes.csv'
        with path.open('w', newline='', encoding='utf8') as stream:
            out = csv.writer(stream)
            out.writerow(['id', 'lema', 'edicao', 'numero', 'caso', 'forma', 'uso', 'origem'])
            out.writerows(rows)
        return path

    def test_copies_articles_and_merges_supplement(self):
        path = self.supplement((1, 'Żółw', 'pl', 'singular', 'genitive', 'żółwia', '', 'direct:x'),
                               (1, 'Żółw', 'pl', 'plural', 'nominative', 'żółwie', '', 'rule:x'))
        target = self.path / 'out.sqlite'
        compact.build(self.source(), target, *compact.load_supplement(path, None, None))
        db = sqlite3.connect(target)
        self.addCleanup(db.close)
        texts = [zlib.decompress(p) for p, in db.execute('SELECT payload FROM article ORDER BY first')]
        self.assertEqual(texts, [b'abcdefg', b'hi'])
        self.assertEqual([f for f, in db.execute('SELECT first FROM article')], [1, 3])
        self.assertEqual(db.execute("SELECT marks,exact FROM word WHERE plain='zolw'").fetchone(), ('124', 'Żółw'))
        extra = json.loads(zlib.decompress(db.execute('SELECT payload FROM extra').fetchone()[0]))
        self.assertEqual(extra, [['żółwie', 7, '', 1], ['żółwia', 1, '', 0]])
        self.assertEqual(db.execute("SELECT lemmas FROM surface WHERE form='żółwia'").fetchone(), ('!Żółw',))

    def test_public_reader(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from read_pack import Pack
        source = self.source()
        first, second = '{"senses":[{"definition":"ż"}]}'.encode(), b'{"forms":[]}'
        source.execute('UPDATE block SET payload=? WHERE id=1', (zlib.compress(first + second),))
        source.execute('UPDATE block SET payload=? WHERE id=2', (zlib.compress(b'{}'),))
        source.executemany('UPDATE entry SET start=?,length=? WHERE id=?',
                           [(0, len(first), 1), (len(first), len(second), 2)])
        path = self.supplement((1, 'Żółw', 'pl', 'plural', 'nominative', 'żółwie', '', 'rule:x'))
        compact.build(source, self.path / 'out.sqlite', *compact.load_supplement(path, None, None))
        pack = Pack(self.path / 'out.sqlite')
        self.addCleanup(pack.db.close)
        turtle, = pack.lookup('Żółw')
        self.assertEqual(turtle['record']['senses'][0]['definition'], 'ż')
        self.assertEqual(turtle['added_forms'], [{'form': 'żółwie', 'number': 'plural', 'case': 'nominative',
                                                  'usage': '', 'generated': True}])
        self.assertEqual([(e['edition'], e['pos'], e['record']) for e in pack.lookup('kot')],
                         [('pl', 'verb', {}), ('en', 'noun', {'forms': []})])
        self.assertEqual(list(pack.lookup('pies')), [])

    def test_rejects_records_from_another_pack(self):
        path = self.supplement((99, 'pies', 'pl', 'singular', 'genitive', 'psa', '', 'direct:x'))
        with self.assertRaises(ValueError):
            compact.build(self.source(), self.path / 'out.sqlite', *compact.load_supplement(path, None, None))

    def test_only_confirmed_records_lose_the_plural(self):
        plural = self.path / 'plural.csv'
        plural.write_text('id,marca_no_xml\n1,sem plural segundo a fonte (blm)\n2,plural não informado\n'
                          '3,sem plural segundo a fonte (blm)\n', encoding='utf8')
        path = self.supplement((3, 'kot', 'pl', 'plural', 'nominative', 'koty', '', 'direct:x'))
        self.assertEqual(compact.load_supplement(path, None, plural)[2], {1})

    def test_homographs_must_agree(self):
        declined = {('sg', 'gen'): {'agrafy'}}
        self.assertEqual(homograph_conflicts([declined, {('sg', 'gen'): {'agrafa'}}]), {0, 1})
        self.assertEqual(homograph_conflicts([declined, {}, dict(declined)]), set())


if __name__ == '__main__':
    unittest.main()
