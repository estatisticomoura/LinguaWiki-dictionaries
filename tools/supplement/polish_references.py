"""Pinned December grammars. Fill gaps only, preserving alternative spellings and usage."""
from collections import defaultdict
import csv,gzip,hashlib,shutil,tempfile,urllib.request
from audit_polish_nouns import ALL,NUM,CASES
from polish_families import BLOCK,GENDERS

VERSION='20261213'
HASHES={'sgjp':'756a395fe4ad771ad76eb2de8066010af304da15e3c85aa67003090c80af15f9',
        'polimorf':'339a36d27ee280daba38b0c53925e840882625663fbc8273f544e93cd79cb57f'}

def source(work,name):
    work.mkdir(exist_ok=True,parents=True)
    dest=work/f'{name}-{VERSION}.tab.gz'
    def valid(path):
        with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()==HASHES[name]
    if dest.is_file() and valid(dest):return dest
    url=f'https://download.sgjp.pl/morfeusz/{VERSION}/{dest.name}'
    print('Baixando',url,flush=True)
    with tempfile.TemporaryDirectory(dir=work) as td:
        tmp=Path(td)/dest.name
        with urllib.request.urlopen(url,timeout=180) as src,tmp.open('wb') as dst:shutil.copyfileobj(src,dst)
        if not valid(tmp):raise ValueError(f'Conteúdo inesperado em {url}')
        tmp.replace(dest)
    return dest

def read(path,names,side,name):
    result=defaultdict(list)
    with gzip.open(path,'rt',encoding='utf8') as f:
        notice=[]
        for line in f:
            notice.append(line)
            if line.startswith('#</COPYRIGHT>'):break
        else:raise ValueError('Aviso de licença ausente')
        side.execute('insert into meta values(?,?)',(name+VERSION,''.join(notice)))
        for line in f:
            if '\tsubst:' not in line:continue
            word,ident,tag,label,usage=line.rstrip('\n').split('\t')
            lemma=ident.split(':')[0]
            if lemma in names:result[lemma].append((word,ident,tag,label,usage))
    return result

def tables(lemma,tags,rows):
    options=defaultdict(lambda:defaultdict(set))
    for word,ident,tag,label,usage in rows:
        p=tag.split(':')
        if p[0]!='subst' or 'pt' in p or label not in ('','nazwa_pospolita'):continue
        if {'m':'masculine','f':'feminine','n':'neuter'}.get(p[3][0]) not in tags:continue
        if p[3].startswith('m'):
            if tags & {'person','personal'} and p[3]!='m1':continue
            if 'inanimate' in tags and p[3]!='m3':continue
            if 'animate' in tags and p[3] not in ('m1','m2'):continue
            if 'nonpersonal' in tags and p[3]=='m1':continue
        for num in p[1].split('.'):
            for case in p[2].split('.'):
                if num in NUM and case in CASES:
                    options[ident,p[3]][NUM[num],CASES[case]].add((word,usage))
    return [t for t in options.values() if t.keys()==ALL and
        {w for w,_ in t['singular','nominative']}=={lemma}]

def agree(lemma,tags,known,refs):
    if len(tags&GENDERS)!=1 or tags & (BLOCK|{'plural','singular','in-plural','in-singular'}):return {}
    choices=[]
    for rows in refs:
        if not rows:continue
        valid=[t for t in tables(lemma,tags,rows) if all(words<={w for w,_ in t[key]} for key,words in known.items())]
        if not valid:return {}
        choices.extend(valid)
    if not choices:return {}
    additions={}
    for k in ALL-known.keys():
        variants=choices[0][k]
        if all(t[k]==variants for t in choices) and all(w and w not in ('?','—','-') for w,u in variants):
            additions[k]=variants
    return additions

def recover(side,records,reverse,work,stats,out):
    pending=[]
    for i,l,ed,tags,base in records:
        if len(tags&GENDERS)!=1 or tags & BLOCK:continue
        known=defaultdict(set,{k:set(v) for k,v in base.items()})
        for n,c,w in side.execute('select number,gram,word from forms where id=?',(i,)):
            known[n,c].add(w)
        if known.keys()!=ALL:pending.append((i,l,ed,tags,known))
    names={l for i,l,ed,t,k in pending}
    data={}
    for name in HASHES:
        print('Conferindo',name,VERSION,flush=True)
        data[name]=read(source(work,name),names,side,name)
    with (out/'referencias.csv').open('w',newline='') as f:
        w=csv.writer(f)
        w.writerow(['id','lema','edicao','origem','celulas','completou'])
        for i,l,ed,tags,known in pending:
            refs={name:d[l] for name,d in data.items() if l in d}
            if not refs:continue
            # Reverse links can belong to another homonym. Use them only as a veto.
            extra=agree(l,tags,known,refs.values())
            if not extra:continue
            for key,words in reverse.get(l,{}).items():
                slot=tuple(key.split('.'))
                if slot in extra and not words<={v for v,u in extra[slot]}:extra.pop(slot)
            if not extra:continue
            origin=VERSION+':'+','.join(refs)
            for (n,c),variants in sorted(extra.items()):
                side.executemany('insert into forms values(?,?,?,?,?,?,?,?)',
                    [(i,l,ed,n,c,v,u,origin) for v,u in sorted(variants)])
            stats['reference_cells']+=len(extra)
            w.writerow([i,l,ed,origin,len(extra),int(len(extra)+len(known)==14)])
