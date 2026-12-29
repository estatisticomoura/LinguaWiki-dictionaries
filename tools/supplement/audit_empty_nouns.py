"""Find exact reverse evidence for nominal records left empty by audit_polish_nouns."""
from pathlib import Path
from collections import Counter,defaultdict
from functools import lru_cache
from audit_polish_nouns import NUM,CASES
import csv,zlib,json,sqlite3,sys
def audit(db,audit_csv,dest):
    with open(audit_csv) as f:empty=[r for r in csv.DictReader(f) if r['status']=='empty']
    names={r['lemma'] for r in empty}
    candidates=reverse_index(db,names)
    counts=Counter()
    Path(dest).parent.mkdir(parents=True,exist_ok=True)
    with open(dest,'w',newline='') as f:
        wr=csv.writer(f);wr.writerow(['id','edicao','lema','celulas_inversas','grafias_diferentes_do_lema','evidencia'])
        for row in empty:
            name=row['lemma'];data=candidates[name]
            forms={w for v in data.values() for w in v if w!=name}
            counts['total']+=1;counts['multiword']+=' ' in name;counts['capitalized']+=name[:1].isupper()
            counts['any']+=bool(data);counts['two']+=len(forms)>=2;counts['full']+=len(data)==14
            wr.writerow([row['id'],row['edition'],name,len(data),len(forms),json.dumps({k:sorted(v) for k,v in data.items()},ensure_ascii=False)])
    print(counts)
def reverse_index(db,names):
    candidates=defaultdict(lambda:defaultdict(set))
    @lru_cache(16)
    def block(i):return zlib.decompress(db.execute("select payload from block where id=?",(i,)).fetchone()[0])
    for word,b,s,n in db.execute("""select exact_key,block_id,start,length from entry e join title t on e.title_id=t.id
        where pos='noun' and senses=0 order by e.id"""):
        record=json.loads(block(b)[s:s+n])
        for item in record.get('analyses',[]):
            lemma=item.get('target')
            if lemma not in names:continue
            tags=set(item.get('tags',[]));num=tags.intersection(NUM.values());case=tags.intersection(CASES.values())
            if len(num)==len(case)==1:candidates[lemma][next(iter(num))+'.'+next(iter(case))].add(word)
    return candidates

if __name__=='__main__':
    audit(sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+'?mode=ro',uri=True),sys.argv[2],sys.argv[3])
