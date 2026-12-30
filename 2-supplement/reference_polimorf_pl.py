"""Read only the noun paradigms requested from a pinned PoliMorf release."""
import gzip,hashlib,shutil,tempfile,urllib.request
from pathlib import Path
from collections import defaultdict

URL='https://download.sgjp.pl/morfeusz/20250216/polimorf-20250216.tab.gz'
SHA='1e72500485c45c9c32d464ec17290c67eb6892b7a880577a824e955651c16c63'

def verify(path):
    with path.open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=SHA:
            raise ValueError(f'PoliMorf inválido: {path}')

def download(work):
    path=work/URL.split('/')[-1]
    if not path.is_file():
        work.mkdir(parents=True,exist_ok=True)
        print('Baixando PoliMorf (46 MiB)...',flush=True)
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            temp=Path(tmp)/'dictionary.gz'
            with urllib.request.urlopen(URL,timeout=180) as src,temp.open('wb') as dst:
                shutil.copyfileobj(src,dst)
            verify(temp)
            temp.replace(path)
    return path

def extract(path,names):
    verify(path)
    groups=defaultdict(lambda:defaultdict(list))
    with gzip.open(path,'rt',encoding='utf8') as f:
        for line in f:
            if line.startswith('#</COPYRIGHT>'):break
        for line in f:
            if '\tsubst:' not in line:continue
            w,ident,tag,label,usage=line.rstrip('\n').split('\t')
            name=ident.split(':')[0]
            if name in names and tag.startswith('subst:'):
                key=(ident,tag.split(':')[3],label)
                groups[name][key].append((w,tag,[label,usage]))
    return {name:[dict(kind='subst',identifier='PoliMorf/'+key[0],rows=v)
                  for key,v in tables.items()] for name,tables in groups.items()}
