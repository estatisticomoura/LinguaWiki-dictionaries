"""Export only dictionary evidence requested by a previous review, never modify the pack."""
import argparse, csv, io, json, time, zipfile, zlib
from collections import Counter
from pathlib import Path
from review_polish_variants import reference, PACK

def export(args):
    with zipfile.ZipFile(args.report) as archive:
        info=json.loads(archive.read("resumo.json"))
        if info['pacote'] != PACK['version'] or not info.get('indice_sgjp_sha256'):
            raise ValueError('Relatório de outro pacote ou sem índice SGJP')
        items=list(csv.DictReader(io.TextIOWrapper(archive.open("recuperacao.csv"),encoding='utf-8')))
    db,sha=reference(args)
    if not db or sha!=info['indice_sgjp_sha256']:
        raise ValueError('Use --reference com o mesmo sgjp-paradigms.sqlite da revisão anterior')
    if not db.execute("select 1 from sqlite_master where type='table' and name='alias'").fetchone():
        raise ValueError('Índice SGJP sem tabela alias')
    data=Counter()
    seen=set()
    args.output.mkdir(parents=True,exist_ok=True)
    target=args.output/time.strftime('LinguaWiki-evidencias-%Y%m%d-%H%M%S.zip')
    with zipfile.ZipFile(target,'x',zipfile.ZIP_DEFLATED) as output:
        with output.open('evidencias.jsonl','w') as out:
            for i,item in enumerate(items,1):
                if i%5000==0: print(f'{i:,}/{len(items):,}',flush=True)
                lemma=item['lema']
                if lemma in seen:continue
                seen.add(lemma)
                groups={}
                for ident,payload in db.execute("select identifier,payload from segment where lemma=?",(lemma,)):
                    for row in json.loads(zlib.decompress(payload)):
                        if row[1].startswith('subst:'):
                            groups.setdefault((ident,'subst','',''),[]).append(row)
                for ident,aspect,polarity in db.execute("select identifier,aspect,polarity from alias where derived=? and kind='ger'",(lemma,)):
                    for payload, in db.execute("select payload from segment where identifier=?",(ident,)):
                        for row in json.loads(zlib.decompress(payload)):
                            parts=row[1].split(':')
                            if parts[0]=='ger' and parts[-2:]==[aspect,polarity]:
                                groups.setdefault((ident,'ger',aspect,polarity),[]).append(row)
                for key,rows in groups.items():
                    ident,kind,aspect,polarity=key
                    if kind=='ger' and not any(w==lemma and t.split(':')[1]=='sg' and 'nom' in t.split(':')[2].split('.') for w,t,q in rows):
                        continue
                    rec=dict(lemma=lemma,identifier=ident,kind=kind,aspect=aspect,polarity=polarity,rows=rows)
                    out.write((json.dumps(rec,ensure_ascii=False,separators=(',',':'))+'\n').encode())
                    data[kind]+=1
        output.writestr('resumo.json',json.dumps(dict(pacote=info['pacote'],indice_sgjp_sha256=sha,
            lemas_consultados=len(seen),paradigmas=data,source='SGJP · BSD-2-Clause · https://morfeusz.sgjp.pl/doc/license/en'),ensure_ascii=False,indent=2))
    db.close()
    print('Evidências para revisão, sem alterar o dicionário:',target)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('report',type=Path)
    p.add_argument('--work',type=Path,default=Path.home()/'LinguaWiki-local')
    p.add_argument('--reference',type=Path)
    p.add_argument('--output',type=Path,default=Path.home()/'Downloads')
    export(p.parse_args())
