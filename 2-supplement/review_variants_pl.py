"""Read-only review of the 0.6.12 Polish pack, with optional full local SGJP comparison."""
import argparse, csv, gzip, hashlib, json, re, shutil, sqlite3, tempfile, time, urllib.request, zipfile, zlib
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from audit_nouns_pl import CASES, NUM, ALL

ROOT=Path(__file__).resolve().parents[1]
PACK=json.loads((ROOT/'languages/pl/pack.json').read_text())['base']
DB_HASH='170e23a22f461d346928b3a96fe1c22dc0ed3f8dfad59af11c8af849ce6bdf2c'
def digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def connect(path):
    return sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
def package(args,tmp):
    candidates=[args.package] if args.package else (
        list(args.work.rglob(PACK['version']+'.sqlite'))+
        list(args.work.rglob(PACK['version']+'.sqlite.gz')))
    if not candidates:
        path=tmp/'pack.sqlite.gz'
        print('Baixando o pacote publicado...',flush=True)
        with urllib.request.urlopen(PACK['url'],timeout=120) as src,path.open('wb') as dst:
            shutil.copyfileobj(src,dst)
        candidates=[path]
    path=candidates[0]
    if path.suffix=='.gz':
        if digest(path)!=PACK['sha256']:raise ValueError('Arquivo compactado diferente do catálogo.')
        with gzip.open(path) as src,(tmp/'pack.sqlite').open('wb') as dst:shutil.copyfileobj(src,dst)
        path=tmp/'pack.sqlite'
    if digest(path)!=DB_HASH:raise ValueError('Pacote diferente do auditado em 0.6.12.')
    return connect(path)

def reference(args):
    paths=[args.reference] if args.reference else list(args.work.rglob('sgjp-paradigms.sqlite'))
    for path in sorted(paths,key=lambda p:p.stat().st_mtime,reverse=True):
        db=connect(path)
        try:
            if db.execute("select value from metadata where key='schema'").fetchone()==('linguawiki.sgjp-paradigms.v1',):
                print('Índice SGJP encontrado:',path,flush=True)
                return db,digest(path)
        except sqlite3.Error:pass
        db.close()
    if args.reference:raise ValueError('Esquema do índice SGJP não reconhecido.')
    print('Sem índice integral do SGJP. A execução usará apenas os paradigmas do pacote.',flush=True)
    return None,None

def slots(rows):
    result=defaultdict(set)
    for word,tag,_ in rows:
        parts=tag.split(':')
        if parts[0] not in ('subst','ger'):continue
        for n in parts[1].split('.'):
            for c in parts[2].split('.'):
                if n in NUM and c in CASES:result[NUM[n],CASES[c]].add(word)
    return result

def candidates(ref,lemma):
    by_id=defaultdict(list)
    for ident,data in ref.execute('select identifier,payload from segment where lemma=?',(lemma,)):
        by_id[ident].extend(r for r in json.loads(zlib.decompress(data)) if r[1].startswith('subst:'))
    return {k:slots(v) for k,v in by_id.items() if v}

def compare(ref,lemma,observed,remaining):
    if not ref:return 'sem_indice',0,0,''
    options=candidates(ref,lemma)
    if not options:return 'sem_correspondencia',0,0,''
    compatible=[]
    for ident,table in options.items():
        overlap=observed.keys() & table.keys()
        if any(observed[k].isdisjoint(table[k]) for k in overlap):continue
        compatible.append((ident,table,overlap))
    if not compatible:return 'divergencia',0,0,''
    if len(compatible)>1:return 'ambiguo',len(compatible),0,''
    ident,table,overlap=compatible[0]
    evidence=len({w for k in overlap for w in observed[k]&table[k] if w!=lemma})
    if evidence<2:return 'evidencia_insuficiente',1,0,ident
    return 'candidato_para_revisao',1,len(remaining & table.keys()),ident

def review(db,ref,refhash,tmp):
    @lru_cache(32)
    def block(key):
        return zlib.decompress(db.execute('select payload from block where id=?',(key,)).fetchone()[0])
    stats=Counter()
    start=time.monotonic()
    condition="e.senses>0 and e.pos in ('noun','verb','adj')"
    total=db.execute('select count(*) from entry e where '+condition).fetchone()[0]
    with (tmp/'variantes.csv').open('w',newline='') as v,(tmp/'recuperacao.csv').open('w',newline='') as f:
        vs=csv.writer(v);out=csv.writer(f)
        vs.writerow(['id','edicao','classe','lema','celula','grafias','rotulos'])
        out.writerow(['id','edicao','lema','faltam','triagem','opcoes','celulas_candidatas','sgjp_id'])
        query="""select e.id,e.edition,e.pos,t.exact_key,e.block_id,e.start,e.length,p.payload,l.gaps
         from entry e join title t on e.title_id=t.id left join link l on l.record_id=e.id
         left join paradigm p on p.id=l.paradigm where """+condition+' order by e.id'
        for i,(rid,ed,pos,lemma,b,start_at,length,p,gaps) in enumerate(db.execute(query),1):
            obj=json.loads(block(b)[start_at:start_at+length])
            stats[pos+'_registros']+=1
            grouped=defaultdict(set);labels=defaultdict(set)
            observed=defaultdict(set)
            for form in obj.get('forms',[]):
                word=form.get('form','').strip()
                if word in ('','?','-','–','—'):continue
                tags=set(form.get('tags',[])+form.get('raw_tags',[]))
                # Preserve the original combined value for human review.
                if re.search(r'\s+lub\s+|\s*/\s*|[\r\n]+|,\s+',word):
                    stats[pos+'_campos_compostos']+=1
                    vs.writerow([rid,ed,pos,lemma,'texto composto',word,' '.join(sorted(tags))])
                if pos=='noun':
                    for n in tags.intersection(NUM.values()):
                        for c in tags.intersection(CASES.values()):
                            observed[n,c].add(word)
            rows=json.loads(zlib.decompress(p)) if p else []
            for word,tag,q in rows:
                # Same complete SGJP tag, including gender, aspect and number.
                grouped[tag].add(word)
                if len(q)>1 and q[1]:labels[tag].add(word+' = '+q[1])
            for tag,words in grouped.items():
                if len(words)>1:
                    stats[pos+'_tags_com_variantes']+=1
                    vs.writerow([rid,ed,pos,lemma,tag,' | '.join(sorted(words)),' | '.join(sorted(labels[tag]))])
            if pos=='noun':
                for n,c,word,_ in json.loads(gaps or '[]'):observed[n,c].add(word)
                for key,values in slots(rows).items():observed[key].update(values)
                required=ALL
                features=set(obj.get('features',[]))
                senses=[set(x.get('tags',[])) for x in obj.get('senses',[]) if x.get('definition')]
                if senses:features.update(set.intersection(*senses))
                pl=any('pt' in tag.split(':') for _,tag,_ in rows) or bool(features & {'plural-only','plurale-tantum'})
                sg=bool(features & {'singular-only','singulare-tantum'})
                if pl!=sg:
                    number='plural' if pl else 'singular'
                    if all(k[0]==number for k in observed):required={k for k in ALL if k[0]==number}
                missing=required-observed.keys()
                if missing:
                    status,num,extra,ident=compare(ref,lemma,observed,missing)
                    stats[status]+=1
                    stats['celulas_candidatas']+=extra
                    out.writerow([rid,ed,lemma,len(missing),status,num,extra,ident])
            if i%10000==0:
                eta=(time.monotonic()-start)*(total-i)/i
                print(f'{i:,}/{total:,} · {i/total:.0%} · restam ~{eta:.0f} s',flush=True)
    summary=dict(pacote=PACK['version'],indice_sgjp_sha256=refhash,contagens=stats,
        aviso='Triagem por grafia e tags. Não valida sentidos nem altera o pacote. As contagens de tags não são contagens de erros.')
    (tmp/'resumo.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    print(json.dumps(summary,ensure_ascii=False,indent=2))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--work',type=Path,default=Path.home()/'LinguaWiki-local')
    parser.add_argument('--package',type=Path)
    parser.add_argument('--reference',type=Path)
    parser.add_argument('--require-reference',action='store_true',help='Exigir o índice SGJP integral antes de baixar o pacote')
    parser.add_argument('--output',type=Path,default=Path.home()/'Downloads')
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as name:
        tmp=Path(name)
        ref,refhash=reference(args)
        if args.require_reference and not ref:
            raise SystemExit('Índice sgjp-paradigms.sqlite não encontrado. Informe --reference /caminho/sgjp-paradigms.sqlite. Nenhum pacote foi baixado.')
        db=package(args,tmp)
        review(db,ref,refhash,tmp)
        db.close()
        if ref:ref.close()
        dest=args.output/time.strftime('LinguaWiki-PL-revisao-%Y%m%d-%H%M%S.zip')
        with zipfile.ZipFile(dest,'x',zipfile.ZIP_DEFLATED) as z:
            for file in ('variantes.csv','recuperacao.csv','resumo.json'):z.write(tmp/file,file)
        print('Relatório:',dest)
if __name__=='__main__':main()
