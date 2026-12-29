"""One local pass from the pinned XML-derived pack and SGJP to audited noun forms."""
import argparse, csv, io, json, math, sqlite3, subprocess, sys, tempfile, time, zipfile
from collections import Counter, defaultdict
from pathlib import Path
from audit_polish_nouns import audit
from build_polish_supplement import INDEX, OUTPUT, build, evidence
from classify_polish_gaps import classify
from export_polish_evidence import export
from polish_secondary import download
from review_polish_variants import PACK, ROOT, digest, package

ARCHIVES = ['ea75435da38791570d8f580f4aa451a44c6234def971149b6b85af9830655cb6',
            '84db6809509a692d76feae1361034c04c4110c410f55afd50f24dc9742af963f']

def inputs(args, tmp, baseline):
    if not args.reference:
        saved = {digest(p):p for p in args.downloads.glob('LinguaWiki-evidencias-*.zip')}
        if all(h in saved for h in ARCHIVES):
            print('Reutilizando as duas exportações SGJP verificadas.', flush=True)
            return [evidence(saved[h]) for h in ARCHIVES]
    # Recreate evidence from the full index without manually moving reports.
    with baseline.open() as src:
        names = sorted({r['lemma'] for r in csv.DictReader(src) if r['missing']})
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(['lema'])
    writer.writerows((name,) for name in names)
    args.report = tmp/'request.zip'
    args.output = tmp/'sgjp'
    with zipfile.ZipFile(args.report,'w') as z:
        z.writestr('resumo.json',json.dumps(dict(pacote=PACK['version'],indice_sgjp_sha256=INDEX)))
        z.writestr('recuperacao.csv',buf.getvalue())
    export(args)
    data = evidence(next(args.output.glob('*.zip')))
    return data, data

def report(path, baseline, output, supplement):
    db = sqlite3.connect(supplement.resolve().as_uri()+'?mode=ro',uri=True)
    if db.execute('pragma integrity_check').fetchone()!=('ok',):
        raise ValueError('Complemento corrompido')
    additions = defaultdict(set)
    with (output/'fontes.csv').open('w',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['id','lema','edicao','numero','caso','forma','uso','origem'])
        for row in db.execute('select * from forms'):
            writer.writerow(row)
            additions[row[0]].add('.'.join(row[3:5]))
    db.close()
    counts = Counter()
    coverage = output/'substantivos.csv'
    with baseline.open() as src,coverage.open('w',newline='') as dest:
        writer=csv.writer(dest)
        writer.writerow(['id','edicao','lema','celulas_exigidas','celulas_adicionadas','faltantes'])
        for r in csv.DictReader(src):
            missing=set(r['missing'].split())
            added=additions.pop(int(r['id']),set())
            if not added<=missing:raise ValueError(('Sobreposição',r['id'],added-missing))
            left=missing-added
            required=int(r['required'])
            writer.writerow([r['id'],r['edition'],r['lemma'],required,len(added),' '.join(sorted(left))])
            counts['registros']+=1
            counts['completos_base']+=int(not missing)
            counts['completos' if not left else 'vazios' if len(left)==required else 'parciais']+=1
            counts['celulas']+=required
            counts['preenchidas']+=required-len(left)
            counts['completos_com_divergencia_original']+=int(not left and bool(r['after_normalization']))
    if additions:raise ValueError('IDs sem correspondência no pacote')
    counts['faltam_para_95']=max(0,math.ceil(counts['registros']*95/100)-counts['completos'])
    counts['percentual']=round(100*counts['completos']/counts['registros'],4)
    classify(path,coverage,output/'lacunas.csv')
    text=json.dumps(counts,indent=2)
    print(text,flush=True)
    (output/'cobertura.json').write_text(text)
    return counts

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work',type=Path,default=Path.home()/'LinguaWiki-local')
    parser.add_argument('--downloads',type=Path,default=Path.home()/'Downloads')
    for key in ('package','reference','polimorf'):
        parser.add_argument('--'+key,type=Path)
    args=parser.parse_args()
    args.downloads.mkdir(exist_ok=True,parents=True)
    subprocess.run([sys.executable,'tools/supplement/test_polish_supplement.py'],cwd=ROOT,check=True)
    with tempfile.TemporaryDirectory() as directory:
        tmp=Path(directory)
        db=package(args,tmp)
        path=Path(db.execute('pragma database_list').fetchone()[2])
        out=tmp/'audit'
        print('1/3 · Auditando a base original',flush=True)
        audit(path,out)
        baseline=out/'nouns.csv'
        print('2/3 · Cruzando SGJP, PoliMorf e formas inversas',flush=True)
        primary,secondary=inputs(args,tmp,baseline)
        build(db,primary,OUTPUT,secondary,args.polimorf or download(args.work),args.work)
        for filename in ('familias.csv','identidades.csv','referencias.csv'):
            (out/filename).write_bytes((OUTPUT/filename).read_bytes())
        db.close()
        print('3/3 · Validando as células e classificando lacunas',flush=True)
        counts=report(path,baseline,out,OUTPUT/'sgjp-nouns-v1.sqlite')
        target=args.downloads/time.strftime('LinguaWiki-cobertura-%Y%m%d-%H%M%S.zip')
        with zipfile.ZipFile(target,'x',zipfile.ZIP_DEFLATED) as archive:
            for p in out.iterdir():archive.write(p,p.name)
        print(target,flush=True)
        if counts['completos']<89222:raise ValueError('Regressão frente à versão 0.6.21')

if __name__=='__main__':main()
