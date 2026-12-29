"""Build a read-only, pack-specific SGJP supplement. No changes to the source DB."""
import argparse, gzip, shutil, json, sqlite3, tempfile, zipfile, zlib, os
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from review_polish_variants import ROOT, PACK, slots, package
from audit_polish_nouns import NUM, CASES, ALL, alternatives

INDEX='ecd0f2fcf58c0a894dfff90924032b7fc6a2573def9ef0bc277abb11d0f0c7ce'
OUTPUT=ROOT/'build/polish-supplement'
def evidence(path):
    groups=defaultdict(list)
    with zipfile.ZipFile(path) as archive:
        info=json.loads(archive.read('resumo.json'))
        if info['pacote']!=PACK['version'] or info['indice_sgjp_sha256']!=INDEX:
            raise ValueError('O pacote ou a referência SGJP não corresponde a esta versão.')
        totals=Counter()
        for line in archive.open('evidencias.jsonl'):
            e=json.loads(line)
            assert e['kind'] in ('ger','subst')
            for w,t,q in e['rows']:
                fields=t.split(':')
                assert w and fields[0]==e['kind'] and len(fields)>=4
                if e['kind']=='ger':assert fields[-2:]==[e['aspect'],e['polarity']]
            groups[e['lemma']].append(e)
            totals[e['kind']]+=1
        if totals!=info['paradigmas']:raise ValueError('Contagens SGJP inconsistentes')
    return groups

def match(lemma,groups,observed,missing,features):
    if not groups:return 'no_match',{}
    if len({w for words in observed.values() for w in words if w!=lemma})<2:return 'weak',{}
    if features.intersection({'plural-only','singular-only','plurale-tantum','singulare-tantum','plural','singular','indeclinable','uncountable','mass-noun'}):
        return 'restricted',{}
    options=[]
    for e in groups:
        table=slots(e['rows'])
        if lemma not in table.get(('singular','nominative'),set()):continue
        genders={t.split(':')[3][0] for _,t,_ in e['rows']}
        if any(x in features and y not in genders for x,y in [('feminine','f'),('masculine','m'),('neuter','n')]):continue
        if any('pt' in t.split(':') for _,t,_ in e['rows']):continue
        shared=table.keys() & observed.keys()
        if any(observed[k].isdisjoint(table[k]) for k in shared):continue
        witnesses={w for k in shared for w in observed[k]&table[k] if w!=lemma}
        if len(witnesses)<2:continue
        options.append((e,table))
    if not options:return 'incompatible',{}
    direct=[o for o in options if o[0]['kind']=='subst']
    preferred=direct or options
    if len(preferred)!=1:return 'ambiguous',{}
    e,table=preferred[0]
    if any(table[k].isdisjoint(other[k]) for _,other in options for k in table.keys() & other.keys()):return 'ambiguous',{}
    additions=defaultdict(set)
    for word,tag,extra in e['rows']:
        for key in slots([(word,tag,extra)]).keys() & missing:
            additions[key].add((word,extra[1] if len(extra)>1 else '',e['identifier']))
    return (e['kind'] if additions else 'no_gain'),additions

def ger_vocatives(lemma,e,observed,remaining):
    """Potential nominal use only. Keep separate from directly attested SGJP slots."""
    if e['kind']!='ger' or not lemma.endswith(('nie','cie')) or not remaining:return {}
    if any(c!='vocative' for n,c in remaining):return {}
    if any(t.split(':')[3]!='n' for _,t,_ in e['rows']):return {}
    table=slots(e['rows'])
    if any(not table.get(k) for k in ALL if k[1]!='vocative'):return {}
    if any(observed[k]!=table[k] for k in observed.keys() & table.keys()):return {}
    result={}
    for num in NUM.values():
        nom=table[num,'nominative']
        voc=(num,'vocative')
        if len(nom)!=1 or table[num,'accusative']!=nom:return {}
        if voc in observed and observed[voc]!=nom:return {}
        if voc in remaining:
            for word,tag,extra in e['rows']:
                if (num,'nominative') in slots([(word,tag,extra)]):
                    result.setdefault(voc,set()).add((word,extra[1] if len(extra)>1 else '',
                        'rule:ger-voc:'+e['identifier']))
    return result

def verbal_evidence(lemma,entry,features,definitions,reverse):
    if entry['kind']!='ger' or 'neuter' not in features or features & {
        'masculine','feminine','singular','plural','plural-only','singular-only','plurale-tantum',
        'singulare-tantum','uncountable','indeclinable','mass-noun'}:return {}
    verb=entry['identifier'].split(':')[0]
    if not any(d.strip()=='rzecz. odczas. od '+verb for d in definitions):return {}
    table=slots(entry['rows'])
    if table.get(('singular','nominative'))!={lemma}:return {}
    voc=ger_vocatives(lemma,entry,{},ALL-table.keys())
    if len(voc)!=2:return {}
    result=defaultdict(set)
    for w,t,q in entry['rows']:
        for k in slots([(w,t,q)]):
            result[k].add((w,q[1] if len(q)>1 else '',entry['identifier']))
    result.update(voc)
    if any(not words<={w for w,_,_ in result.get(tuple(k.split('.')),set())}
           for k,words in reverse.items()):return {}
    return result

def recover_empty(db,extra,empty,stats,missing_groups,definitions):
    """Preserve previous recoveries before applying additional direct evidence."""
    from audit_empty_nouns import reverse_index
    reverse=reverse_index(db,set(empty))
    for lemma,targets in empty.items():
        if len(targets)!=1 or lemma not in reverse:continue
        rid,edition,tid,features,known=targets[0]
        donors=db.execute("""select e.id,p.payload from entry e join link l on l.record_id=e.id
            join paradigm p on p.id=l.paradigm where e.title_id=? and e.edition<>?
            and e.pos='noun' and e.senses>0""",(tid,edition)).fetchall()
        if len(donors)!=1:continue
        donor,payload=donors[0]
        rows=json.loads(zlib.decompress(payload))
        evidence={k:set(v) for k,v in reverse[lemma].items()}
        for key,words in known.items():
            evidence.setdefault('.'.join(key),set()).update(words)
        additions=validated_reverse(lemma,features,evidence,rows)
        for k in known:additions.pop(k,None)
        if not additions:continue
        stats['partial_complete' if known else 'reverse_complete']+=1
        stats['reverse_cells']+=len(additions)
        for (num,case),values in additions.items():
            extra.executemany('insert into forms values(?,?,?,?,?,?,?,?)',
                [(rid,lemma,edition,num,case,w,u,'linked:'+str(donor)) for w,u in sorted(values)])

    for lemma,targets in empty.items():
        candidates=missing_groups.get(lemma,[])
        if not candidates:continue
        for rid,edition,tid,features,known in targets:
            if known or extra.execute("select 1 from forms where id=?",(rid,)).fetchone():continue
            if len(candidates)!=1:
                stats['empty_ambiguous']+=1
                continue
            candidate=candidates[0]
            if candidate['kind']!='subst':
                rows=verbal_evidence(lemma,candidate,features,definitions.get(rid,[]),reverse.get(lemma,{}))
                if rows:
                    for (num,case),values in rows.items():
                        extra.executemany('insert into forms values(?,?,?,?,?,?,?,?)',
                            [(rid,lemma,edition,num,case,*row) for row in sorted(values)])
                    stats['verbal_linked']+=1
                else:stats['empty_verbal']+=1
                continue
            witnesses=reverse.get(lemma,{})
            additions=validated_reverse(lemma,features,witnesses,candidate['rows'],direct=True)
            if not additions:
                stats['empty_incompatible']+=1
                continue
            stats['empty_confirmed' if witnesses else 'empty_direct']+=1
            stats['empty_cells']+=len(additions)
            for (num,case),values in additions.items():
                extra.executemany('insert into forms values(?,?,?,?,?,?,?,?)',
                    [(rid,lemma,edition,num,case,w,u,'direct:'+candidate['identifier']) for w,u in sorted(values)])

def validated_reverse(lemma,features,reverse,rows,direct=False):
    genders=features & {'masculine','feminine','neuter'}
    if len(genders)!=1 or features & {'plural-only','singular-only','plurale-tantum','singulare-tantum',
            'plural','singular','indeclinable','uncountable','mass-noun'}:return {}
    if not direct and len({w for words in reverse.values() for w in words if w!=lemma})<2:return {}
    table=slots(rows)
    if set(table)!=ALL or table['singular','nominative']!={lemma}:return {}
    if any(not words<=table.get(tuple(k.split('.')),set()) for k,words in reverse.items()):return {}
    result=defaultdict(set)
    for word,tag,extra in rows:
        parts=tag.split(':')
        if parts[0]!='subst' or 'pt' in parts or parts[3][0]!=next(iter(genders))[0]:return {}
        if 'masculine' in genders:
            if 'personal' in features and parts[3]!='m1':return {}
            if 'nonpersonal' in features and parts[3]=='m1':return {}
            if 'inanimate' in features and parts[3]!='m3':return {}
            if 'animate' in features and parts[3] not in ('m1','m2'):return {}
        for key in slots([(word,tag,extra)]):
            result[key].add((word,extra[1] if len(extra)>1 else ''))
    return result

def consensus(lemma,features,known,candidates,reverse=None):
    """Only use paradigms agreeing on all missing cells, including usage labels."""
    if features & {'alternative','alt-of','Middle Polish','Old Polish'}:return {}
    if any(x['kind']!='subst' for x in candidates):return {}
    evidence={'.'.join(k):v for k,v in known.items()}
    for k,words in (reverse or {}).items():
        evidence[k]=evidence.get(k,set())|words
    options=[]
    for entry in candidates:
        rows=entry['rows']
        if 'person' in features and any(t.split(':')[3]!='m1' for _,t,_ in rows) and 'masculine' in features:continue
        table=validated_reverse(lemma,features,evidence,rows,direct=True)
        if table:options.append((entry['identifier'],{k:v for k,v in table.items() if k not in known}))
    if not options or any(t!=options[0][1] for _,t in options):return {}
    source='consensus:'+'|'.join(sorted({i for i,_ in options}))
    return {k:{(w,u,source) for w,u in v} for k,v in options[0][1].items()}

def build(db,groups,out,missing_groups=None,secondary=None,work=None):
    @lru_cache(32)
    def block(key):return zlib.decompress(db.execute('select payload from block where id=?',(key,)).fetchone()[0])
    multi=set(db.execute("select title_id,edition from entry group by title_id,edition having count(*)>1"))
    stats=Counter()
    empty=defaultdict(list)
    citations=[]
    nominal=[]
    from polish_families import Families
    candidates=[]
    families=Families()
    pending=[]
    ambiguous=set(db.execute("select title_id,edition from entry where senses>0 group by title_id,edition having count(*)>1"))
    definitions={}
    out.mkdir(parents=True,exist_ok=True)
    dest=out/'sgjp-nouns-v1.sqlite'
    tmp=out/('tmp-'+str(os.getpid())+'.sqlite')
    extra=sqlite3.connect(tmp)
    extra.executescript("""create table forms(id integer,lemma text,edition text,number text,gram text,word text,usage text,source text,
        primary key(id,number,gram,word,usage)) without rowid;
        create table meta(key text primary key,value text);""")
    extra.executemany('insert into meta values(?,?)',db.execute("select key,value from meta where key in ('attribution','grammar_license_notice','generation')"))
    extra.execute('insert into meta values(?,?)',('index_sha256',INDEX))
    cases = db.execute("""select e.id,t.exact_key,e.edition,e.title_id,e.block_id,e.start,e.length,p.payload,l.gaps
        from entry e join title t on t.id=e.title_id left join link l on l.record_id=e.id
        left join paradigm p on p.id=l.paradigm where e.pos='noun' and e.senses>0 order by e.id""")
    for i,(rid,lemma,edition,tid,b,start,n,p,gaps) in enumerate(cases,1):
        if i%20000==0:print(f'{i:,} / 111,867',flush=True)
        record=json.loads(block(b)[start:start+n])
        observed=defaultdict(set)
        for f in record.get('forms',[]):
            tags=set(f.get('tags',[])+f.get('raw_tags',[]))
            if f.get('form') in ('','-','?','–','—',None):continue
            for num in tags.intersection(NUM.values()):
                for case in tags.intersection(CASES.values()):
                    observed[num,case].update(alternatives(f['form']))
        ref=json.loads(zlib.decompress(p)) if p else []
        for slot,words in slots(ref).items():observed[slot].update(words)
        for num,case,w,_ in json.loads(gaps or '[]'):observed[num,case].add(w)
        features=set(record.get('features',[]))
        senses=[set(s.get('tags',[])) for s in record.get('senses',[]) if s.get('definition')]
        if senses:features.update(set.intersection(*senses))
        pt=any('pt' in t.split(':') for _,t,_ in ref)
        pl=pt or bool(features & {'plural-only','plurale-tantum'})
        sg=bool(features & {'singular-only','singulare-tantum'})
        required=ALL
        if pl!=sg:
            number='plural' if pl else 'singular'
            if all(k[0]==number for k in observed):required={k for k in ALL if k[0]==number}
        missing=required-observed.keys()
        if missing and required==ALL and not pt:
            candidates.append((rid,lemma,edition,features|set().union(*senses),observed))
        if required==ALL and not pt:
            families.collect(rid,lemma,edition,features|set().union(*senses),observed,missing)
        if not missing:stats['original_complete']+=1;continue
        if required==ALL and (tid,edition) not in ambiguous and not pt:
            options=(missing_groups or {}).get(lemma) or groups.get(lemma)
            if options or secondary:pending.append((rid,lemma,edition,features|set().union(*senses),observed,options))
        # Citation form belongs to this individual lexical record even for
        # homographs. Do not transfer any other record's inflections.
        flags=features|set().union(*senses)
        if (required==ALL and lemma.isalpha() and not flags & {
                'plural','singular','plural-only','singular-only','plurale-tantum','singulare-tantum',
                'indeclinable','alt-of','alternative','uncountable','mass-noun','Middle Polish','Old Polish'}
            and len({w for k,v in observed.items() if k[0]=='singular' for w in v if w!=lemma})>=2):
            if missing=={('singular','nominative')}:
                nominal.append((rid,lemma,edition,missing))
            elif (features & {'masculine','neuter','feminine'}=={'neuter'}
                  and not flags & {'masculine','feminine'} and lemma.endswith(('o','e','ę'))
                  and missing<={('singular',c) for c in ('nominative','accusative','vocative')}
                  and all(observed.get(('singular',c),{lemma})=={lemma} for c in ('nominative','accusative','vocative'))):
                nominal.append((rid,lemma,edition,missing))
        if (tid,edition) in multi:stats['multiple_records']+=1;continue
        if pt:features.add('plural-only')
        candidate=required==ALL and (tid,"en" if edition=="pl" else "pl") not in multi
        status,add=match(lemma,groups.get(lemma),observed,missing,features | set().union(*senses))
        stats[status]+=1
        def citation(present):
            if not features.intersection({'plural','plural-only','plurale-tantum','indeclinable'}) and any(k[0]=='singular' for k in present):
                present.add(('singular','nominative'))
                if {'masculine','inanimate'}<=features and 'animate' not in features and lemma in observed.get(('singular','nominative'),{lemma}):
                    present.add(('singular','accusative'))
            return present
        before=required<=citation(set(observed))
        after=required<=citation(set(observed)|set(add))
        stats['citation_before']+=int(before)
        stats['citation_after']+=int(after)
        if not add:
            if not observed and lemma in (missing_groups or {}):
                definitions[rid]=[x.get('definition','') for x in record.get('senses',[])]
            if (required==ALL and missing and missing<={('singular','nominative'),('singular','accusative')}
                and ('singular','nominative') in missing and not features.intersection({'plural','indeclinable','plural-only','plurale-tantum'})
                and not set().union(*senses).intersection({'plural-only','plurale-tantum','indeclinable'})
                and len({w for k,v in observed.items() if k[0]=='singular' for w in v if w!=lemma})>=2
                and (len(missing)==1 or ({'masculine','inanimate'}<=features and
                    not (features|set().union(*senses)) & {'animate','feminine','neuter','personal'}))):
                citations.append((rid,lemma,edition,missing))
            if candidate:empty[lemma].append((rid,edition,tid,features | set().union(*senses),observed))
            continue
        assert add.keys()<=missing
        stats['cells']+=len(add)
        stats['completed_'+status]+=int(missing<=add.keys())
        stats['gain_'+status]+=int(after and not before)
        if status=='ger':
            source=next(iter(next(iter(add.values()))))[2]
            matches=[e for e in groups[lemma] if e['kind']=='ger' and e['identifier']==source]
            if len(matches)==1:
                rules=ger_vocatives(lemma,matches[0],observed,missing-add.keys())
                stats['rule_cells']+=len(rules)
                stats['rule_completed']+=int(bool(rules) and missing<=add.keys()|rules.keys())
                add.update(rules)
        for (num,case),values in sorted(add.items()):
            extra.executemany('insert into forms values(?,?,?,?,?,?,?,?)',
                [(rid,lemma,edition,num,case,*row) for row in sorted(values)])
    recover_empty(db,extra,empty,stats,missing_groups or {},definitions)
    for rid,lemma,edition,missing in citations:
        if extra.execute('select 1 from forms where id=?',(rid,)).fetchone():continue
        for n,c in sorted(missing):
            extra.execute('insert into forms values(?,?,?,?,?,?,?,?)',
                (rid,lemma,edition,n,c,lemma,'','title' if c=='nominative' else 'rule:inanimate'))
        stats['title_complete']+=1
        stats['title_cells']+=len(missing)
    from audit_empty_nouns import reverse_index
    review=[row for row in pending if not extra.execute('select 1 from forms where id=?',(row[0],)).fetchone()]
    more={}
    if secondary:
        from polish_secondary import extract,SHA
        more=extract(secondary,{row[1] for row in review if not row[-1]})
        stats['polimorf_lemmas']=len(more)
        extra.execute('insert into meta values(?,?)',('polimorf_sha256',SHA))
    review=[row for row in review if row[-1] or row[1] in more]
    reverse=reverse_index(db,{row[1] for row in candidates})
    for rid,lemma,edition,features,observed,options in review:
        origin='consensus' if options else 'polimorf'
        if not options:
            options=more[lemma]
            if len(options)!=1 or any(q[0] and q[0]!='nazwa_pospolita' for _,_,q in options[0]['rows']):continue
        additions=consensus(lemma,features,observed,options,reverse.get(lemma))
        # Missing gender in the XML: require a unique noun paradigm and at least
        # two distinct inflected witnesses. Recheck every observed cell below.
        if not additions and len(options)==1 and options[0]['kind']=='subst' and not features & {
                'masculine','feminine','neuter','common-gender','gender-neutral'}:
            words={w for data in (observed,reverse.get(lemma,{})) for values in data.values()
                   for w in values if w!=lemma}
            genders={t.split(':')[3] for _,t,_ in options[0]['rows']}
            if len(words)>=2 and len(genders)==1:
                gender={'f':'feminine','n':'neuter','m1':'masculine','m2':'masculine','m3':'masculine'}.get(next(iter(genders)))
                if gender and (gender=='masculine' or not features & {'personal','animate','inanimate','person'}):
                    additions=consensus(lemma,features|{gender},observed,options,reverse.get(lemma))
                    if additions:stats['gender_from_witnesses']+=1
        if not additions:continue
        stats[origin+('_partial' if observed else '_empty')]+=1
        stats[origin+'_cells']+=len(additions)
        for (num,case),values in additions.items():
            extra.executemany('insert into forms values(?,?,?,?,?,?,?,?)',
                [(rid,lemma,edition,num,case,*row) for row in sorted(values)])
    for rid,lemma,edition,missing in nominal:
        if extra.execute('select 1 from forms where id=?',(rid,)).fetchone():continue
        for n,c in sorted(missing):
            extra.execute('insert into forms values(?,?,?,?,?,?,?,?)',
                (rid,lemma,edition,n,c,lemma,'','title' if c=='nominative' else 'rule:neuter'))
        stats['record_citation' if len(missing)==1 else 'neuter_identity']+=1
    families.apply(extra,out,stats,candidates,reverse,db)
    from polish_references import recover
    recover(extra,candidates,reverse,work or Path.home()/"LinguaWiki-local",stats,out)
    extra.execute('create table folded(key text, title_id integer, primary key(key,title_id)) without rowid')
    mapping=str.maketrans('ąćęłńóśźż','acelnoszz')
    extra.executemany('insert into folded values(?,?)',
        ((key.translate(mapping),i) for i,key in db.execute('select id,search_key from title')
         if key!=key.translate(mapping)))
    extra.execute('create index reverse on forms(word,lemma)')
    extra.execute('insert into meta values(?,?)',('audit',json.dumps(stats)))
    extra.commit()
    assert extra.execute('pragma integrity_check').fetchone()==('ok',)
    extra.close()
    tmp.replace(dest)
    bundle=out/'assets'
    bundle.mkdir(exist_ok=True)
    with dest.open('rb') as src, gzip.open(out/'nouns.gz','wb',compresslevel=6) as dst:
        shutil.copyfileobj(src,dst)
    (out/'nouns.gz').replace(bundle/'sgjp-nouns-v1.bin')
    print(json.dumps(stats,indent=2),dest)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('evidence',type=Path)
    parser.add_argument('--polimorf',type=Path)
    parser.add_argument('--missing',type=Path,help='Segundo ZIP, somente para substantivos vazios')
    parser.add_argument('--work',type=Path,default=Path.home()/'LinguaWiki-local')
    parser.add_argument('--package',type=Path)
    args=parser.parse_args()
    groups=evidence(args.evidence)
    missing_groups={}
    if args.missing:
        with zipfile.ZipFile(args.missing) as archive:
            if json.loads(archive.read('resumo.json'))['lemas_consultados']!=22159:
                raise ValueError('Esperado o relatório de 22.159 lemas para --missing')
        missing_groups=evidence(args.missing)
    with tempfile.TemporaryDirectory() as temp:
        db=package(args,Path(temp))
        from polish_secondary import download
        build(db,groups,OUTPUT,missing_groups,args.polimorf or download(args.work),args.work)
        db.close()
if __name__=='__main__':main()
