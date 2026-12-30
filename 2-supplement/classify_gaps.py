"""Classify outstanding records without treating missing data as grammatical exceptions."""
import csv,sqlite3,json,zlib,sys
from collections import Counter
from functools import lru_cache
from pathlib import Path

def classify(package,coverage,destination):
    db=sqlite3.connect(Path(package).resolve().as_uri()+'?mode=ro',uri=True)
    @lru_cache(16)
    def block(i):return zlib.decompress(db.execute('select payload from block where id=?',(i,)).fetchone()[0])
    counts=Counter()
    with open(coverage) as f,open(destination,'w',newline='') as g:
        out=csv.writer(g)
        out.writerow(['id','lema','edicao','estado','grupo','tags','faltantes'])
        for row in csv.DictReader(f):
            if not row['faltantes']:continue
            rid=row['id'];lemma=row['lema']
            b,s,n=db.execute('select block_id,start,length from entry where id=?',(rid,)).fetchone()
            r=json.loads(block(b)[s:s+n])
            tags=set(r.get('features',[]))
            senses=[set(x.get('tags',[])) for x in r.get('senses',[]) if x.get('definition')]
            if senses:tags.update(set.intersection(*senses))
            state='vazio' if len(row['faltantes'].split())==int(row['celulas_exigidas']) else 'parcial'
            if 'indeclinable' in tags:group='indeclinável'
            elif tags & {'plural-only','singular-only','plurale-tantum','singulare-tantum'}:group='número restrito'
            elif tags & {'plural','singular','uncountable','mass-noun'}:group='revisar número'
            elif ' ' in lemma:group='expressão'
            elif not lemma.isalpha() or lemma.isupper():group='sigla ou grafia especial'
            elif lemma[:1].isupper():group='inicial maiúscula'
            elif lemma.endswith(('nie','cie')):group='terminação -nie/-cie'
            else:group='outros'
            counts[state,group]+=1
            out.writerow([rid,lemma,row['edicao'],state,group,' '.join(sorted(tags)),row['faltantes']])
    print(counts)
    db.close()
if __name__=='__main__':classify(*sys.argv[1:])
