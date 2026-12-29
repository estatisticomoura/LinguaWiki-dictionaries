"""Read-only lexical noun audit. Run with Python 3 and the published .sqlite or .sqlite.gz."""
import re
import argparse, csv, gzip, hashlib, json, sqlite3, tempfile, shutil, zlib
from collections import Counter, defaultdict
from pathlib import Path
from functools import lru_cache

CASES = dict(zip('nom gen dat acc inst loc voc'.split(),
                 'nominative genitive dative accusative instrumental locative vocative'.split()))
NUM = {'sg':'singular','pl':'plural'}
ALL = {(n,c) for n in NUM.values() for c in CASES.values()}

def alternatives(form):
    for token in re.split(r'\s+(?:lub|/)\s+|[\n,;()]',form):
        text=re.sub(r'^(?:przest|daw|rzad|pot|reg)\.\s+', '',token.strip())
        if text: yield text

def audit(path, output):
    db = sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)
    db.execute('pragma cache_size=-131072')
    @lru_cache(32)
    def block(i):
        return zlib.decompress(db.execute('select payload from block where id=?',(i,)).fetchone()[0])
    multiple = set(db.execute("select title_id, edition from entry where pos='noun' group by title_id, edition having count(*)>1"))
    counts = defaultdict(Counter)
    unique = defaultdict(list)
    translations=Counter()
    output.mkdir(parents=True,exist_ok=True)
    print('Checking database...',flush=True)
    if db.execute('pragma quick_check').fetchone()[0]!='ok': raise ValueError('Invalid database')
    total = db.execute("select count(*) from entry where pos='noun' and senses>0").fetchone()[0]
    with (output/'nouns.csv').open('w',newline='',encoding='utf-8') as file:
        out=csv.writer(file)
        out.writerow(['id','edition','lemma','status','number','wiki','sgjp','combined','required','missing','disagreements','predictions_to_verify','after_normalization','details','citation_model_added'])
        rows=db.execute("""select e.id,e.edition,t.exact_key,e.block_id,e.start,e.length,p.payload,l.gaps,e.title_id
         from entry e join title t on e.title_id=t.id left join link l on l.record_id=e.id
         left join paradigm p on p.id=l.paradigm where e.pos='noun' and e.senses>0 order by e.id""")
        for idx,(rid,ed,lemma,b,start,length,p,gaps,tid) in enumerate(rows,1):
            r=json.loads(block(b)[start:start+length])
            wiki,ref=defaultdict(set),defaultdict(set)
            features=set(r.get('features',[]))
            senses=[set(x.get('tags',[])) for x in r.get('senses',[]) if x.get('definition')]
            if senses: features.update(set.intersection(*senses))
            pt=False
            for f in r.get('forms',[]):
                tags=set(f.get('tags',[])+f.get('raw_tags',[]))
                if f.get('form') in ('','-','?','–','—',None):continue
                for n in tags.intersection(NUM.values()):
                    for c in tags.intersection(CASES.values()):wiki[n,c].add(f['form'])
            if p:
                for word,tag,_ in json.loads(zlib.decompress(p)):
                    a=tag.split(':')
                    if a[0] not in ('subst','ger'):continue
                    pt |= 'pt' in a
                    for n in a[1].split('.'):
                        for c in a[2].split('.'):
                            if n in NUM and c in CASES:ref[NUM[n],CASES[c]].add(word)
                for n,c,word,_ in json.loads(gaps):
                    if (n,c) in ALL:wiki[n,c].add(word)
            indices=Counter(str(x.get("sense_index") or x.get("source_index") or "") for x in r.get("senses",[]) if x.get('definition'))
            for term in r.get("translations",[]):
                sense=str(term.get("sense_index") or "")
                translations["matched" if sense and indices[sense]==1 else "ambiguous" if sense and indices[sense]>1 else "unmatched" if sense else "no_index"]+=1
            present=wiki.keys()|ref.keys()
            sg=bool(features & {'singular-only','singulare-tantum'})
            pl=pt or bool(features & {'plural-only','plurale-tantum'})
            restricted='plural' if pl and not sg else 'singular' if sg and not pl else ''
            contradiction=(sg and pl) or bool(restricted and any(n!=restricted for n,c in present))
            if contradiction:restricted=''
            required={slot for slot in ALL if not restricted or slot[0]==restricted}
            missing=required-present
            conflict={s for s in wiki.keys() & ref.keys() if wiki[s].isdisjoint(ref[s])}
            residual={s for s in conflict if ref[s].isdisjoint(alt for form in wiki[s] for alt in alternatives(form))}
            inferred=set()
            if 'plural' not in features and 'indeclinable' not in features and not restricted:
                if any(n=='singular' for n,c in present):
                    inferred.add(('singular','nominative'))
                    if {'masculine','inanimate'}<=features:inferred.add(('singular','accusative'))
                if lemma=='mleko' or ('neuter' in features and lemma.endswith(('nie','cie'))):
                    inferred.update(s for s in ALL if s[0]=='singular')
            predicted=missing & inferred
            # Retrospective agreement on attested cells, not independent validation.
            if 'neuter' in features and lemma.endswith(('nie','cie')):
                for case,ending in zip(CASES.values(),['e','a','u','e','em','u','e']):
                    truth=ref.get(('singular',case))
                    if truth:
                        counts['neuter_ending_check']['tested']+=1
                        counts['neuter_ending_check']['mismatches']+=int(lemma[:-1]+ending not in truth)
            if ('singular','nominative') in ref:
                counts['citation_check']['tested']+=1
                counts['citation_check']['mismatches']+=int(lemma not in ref['singular','nominative'])
            if {'masculine','inanimate'}<=features and ('singular','accusative') in ref:
                counts['accusative_check']['tested']+=1
                counts['accusative_check']['mismatches']+=int(lemma not in ref['singular','accusative'])
            eligible=(tid,ed) not in multiple and not pt and not features.intersection({'plural','plural-only','plurale-tantum','indeclinable'}) and any(n=='singular' for n,c in present)
            supply={('singular','nominative')} if eligible else set()
            if eligible and {'masculine','inanimate'}<=features and 'animate' not in features:
                nom = ref.get(('singular','nominative')) or wiki.get(('singular','nominative'))
                if not nom or lemma in nom:supply.add(('singular','accusative'))
            counts['citation_model']['additional_complete']+=int(bool(missing) and missing<=supply)
            counts['citation_model']['additional_cells']+=len(missing & supply)
            status='restricted' if not missing and restricted else 'full' if not missing else 'partial' if present else 'empty'
            for group in ['all',ed]:
                stats=counts[group]
                stats.update([status,'records'])
                stats['cells']+=len(required)-len(missing)
                stats['required']+=len(required)
                for key,yes in [('linked',p is not None),('wiki_full',required<=wiki.keys()),('ref_full',required<=ref.keys()),
                        ('conflict',bool(conflict)),('after_normalization',bool(residual)),('full_clean',not missing and not residual and not contradiction),('contradiction',contradiction),('missing_one_number',bool(missing) and len({n for n,c in present})==1),
                        ('possible_by_rule',bool(missing) and missing<=predicted),('restricted_marked',bool(restricted))]:
                    if yes:stats[key]+=1
            unique[lemma].append(status)
            fmt=lambda slots:' '.join(n+'.'+c for n,c in sorted(slots))
            out.writerow([rid,ed,lemma,status,restricted,len(wiki),len(ref),len(present),len(required),fmt(missing),fmt(conflict),fmt(predicted),fmt(residual),
                ' | '.join(n+'.'+c+' '+str(sorted(wiki[n,c]))+' vs '+str(sorted(ref[n,c])) for n,c in sorted(conflict)),fmt(missing & supply)])
            if idx%10000==0:print(f'{idx:,}/{total:,}',flush=True)
    assert idx==total
    counts['translations']=translations
    counts['titles']={'distinct':len(unique),'all_records_complete':sum(set(s)<={'full','restricted'} for s in unique.values())}
    counts['excluded_form_or_other_no_senses']=db.execute("select count(*) from entry where pos='noun' and senses=0").fetchone()[0]
    counts['db_sha256']=hashlib.file_digest(path.open('rb'),'sha256').hexdigest()
    data=json.dumps(counts,ensure_ascii=False,indent=2)
    (output/'summary.json').write_text(data+'\n')
    print(data)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('package',type=Path)
    parser.add_argument('--output',type=Path,default=Path('noun-audit'))
    a=parser.parse_args()
    if a.package.suffix=='.gz':
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'package.sqlite'
            with gzip.open(a.package) as f,db.open('wb') as g:shutil.copyfileobj(f,g)
            audit(db,a.output)
    else:audit(a.package,a.output)
