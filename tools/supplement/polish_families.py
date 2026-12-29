"""Learn case endings from original Polish noun records. Never invent a number."""
from collections import defaultdict,Counter
import csv,hashlib
from audit_polish_nouns import CASES,NUM

ORDER=tuple(CASES.values())
GENDERS={'masculine','feminine','neuter'}
BLOCK=set('alternative alt-of indeclinable archaic obsolete dialectal regional abbreviation initialism plural-only singular-only plurale-tantum singulare-tantum mass-noun uncountable'.split())|{'Middle Polish','Old Polish'}

def category(tags):
    if tags & BLOCK:return None
    if 'plural' in tags:
        return 'nonvirile' if 'nonvirile' in tags and 'virile' not in tags else None
    genders=tags & {'masculine','feminine','neuter'}
    if len(genders)!=1:return None
    gender=next(iter(genders))
    if gender=='masculine' and ('inanimate' not in tags or tags & {'person','personal','animate'}):return None
    return gender

def identity(lemma,cat,n,table):
    if not cat or not lemma.isalpha() or (cat=='nonvirile')!=(n=='plural'):return {}
    if not {'genitive','dative','instrumental','locative'}<=table.keys():return {}
    if len({w for v in table.values() for w in v if w!=lemma})<2:return {}
    stem=lemma[:-1]
    cells={'nominative'}
    if cat=='nonvirile':
        if not lemma.endswith(('y','i','e','a')) or lemma.endswith(('owie','cie')):return {}
        if table['dative']!={stem+'om'} or table['instrumental']!={stem+'ami'} or table['locative']!={stem+'ach'}:return {}
        cells.update(['accusative','vocative'])
    if cat=='neuter' and lemma.endswith(('o','e')) and table['genitive']=={stem+'a'} and table['dative']=={stem+'u'}:
        cells.add('accusative')
        if not lemma.startswith('nie') and lemma.endswith(('nie','cie','stwo','ko')):cells.add('vocative')
    if cat=='masculine':
        if lemma.endswith(('ski','cki','owy','ny')) and table['genitive']=={stem+'ego'} and table['dative']=={stem+'emu'}:
            cells.update(['accusative','vocative'])
        elif table['genitive']=={lemma+'u'} and table['instrumental']=={lemma+'em'}:cells.add('accusative')
    if cat=='feminine' and lemma.endswith('ość') and table['genitive']=={lemma[:-2]+'ści'}:
        cells.add('accusative')
    if any(table.get(c,{lemma})!={lemma} for c in cells):return {}
    return {c:lemma for c in cells-table.keys()}

class Families:
    def __init__(self):
        self.examples=defaultdict(dict)
        self.genders=defaultdict(set)
        self.checks=defaultdict(Counter)
        self.rules={}

    def collect(self,idx,lemma,edition,tags,known,missing):
        self.genders[lemma].update(tags & GENDERS)
        cat=category(tags)
        if not cat or not lemma.isalpha():return
        for n in NUM.values():
            table={c:v for (num,c),v in known.items() if num==n}
            if not table or (cat=='nonvirile' and (n!='plural' or any(k[0]=='singular' for k in known))):continue
            masked={c:v for c,v in table.items() if c not in ('nominative','accusative','vocative')}
            for c,v in identity(lemma,cat,n,masked).items():
                if c in table:self.checks[cat,n,c][v in table[c]]+=1
            if len(table)<7:
                continue
            if not lemma.islower():continue
            words=tuple(next(iter(table[c])) for c in ORDER) if all(len(v)==1 for v in table.values()) else None
            bucket=self.examples[cat,n]
            if lemma in bucket and bucket[lemma]!=words:words=None
            bucket[lemma]=words

    def train(self,out):
        with (out/'familias.csv').open('w',newline='') as f:
            w=csv.writer(f)
            w.writerow(['classe','numero','sufixo','treino','teste','erros_teste','aceita'])
            for (cat,n),examples in sorted(self.examples.items()):
                groups=defaultdict(lambda:[Counter(),Counter()])
                for lemma,words in examples.items():
                    test=hashlib.sha256(lemma.encode()).digest()[0]<64
                    for size in range(2,min(7,len(lemma)-1)):
                        stem=lemma[:-size]
                        pattern=None
                        if words and all(v.startswith(stem) and v.isalpha() for v in words):
                            pattern=tuple(v[len(stem):] for v in words)
                        groups[lemma[-size:]][test][pattern]+=1
                for suffix,(train,test) in sorted(groups.items()):
                    if len(train)!=1 or None in train or sum(train.values())<40:continue
                    pattern=next(iter(train))
                    errors=sum(test.values())-test[pattern]
                    ok=not errors and test[pattern]>=15
                    w.writerow([cat,n,suffix,sum(train.values()),sum(test.values()),errors,int(ok)])
                    if ok:self.rules[cat,n,suffix]=pattern
        with (out/'identidades.csv').open('w',newline='') as f:
            w=csv.writer(f)
            w.writerow(['classe','numero','caso','acertos','divergencias','aceita'])
            for k,v in sorted(self.checks.items()):w.writerow([*k,v[True],v[False],int(self.safe(k))])

    def safe(self,key):
        return self.checks[key][True]>=50 and not self.checks[key][False]

    def predict(self,lemma,cat,n,table):
        if not lemma.islower() or lemma in self.examples[cat,n]:return {}
        if len(table)<3 or len({w for v in table.values() for w in v if w!=lemma})<2:return {}
        for size in range(min(6,len(lemma)-2),1,-1):
            suffix=lemma[-size:]
            pattern=self.rules.get((cat,n,suffix))
            if not pattern:continue
            full=dict(zip(ORDER,[lemma[:-size]+v for v in pattern]))
            if n=='singular' and full['nominative']!=lemma:return {}
            if any(v!={full[c]} for c,v in table.items()):return {}
            return {c:(v,'family:'+cat+':'+suffix) for c,v in full.items() if c not in table}
        return {}

    def apply(self,db,out,stats,records,reverse,main):
        self.train(out)
        stats['families']=len(self.rules)
        skip={i for i, in db.execute('select distinct id from forms')}
        ambiguous={l for l, in main.execute("""select t.exact_key from entry e join title t on e.title_id=t.id
            where e.pos='noun' and e.senses>0 group by e.title_id,e.edition having count(*)>1""")}
        for idx,lemma,ed,tags,known in records:
            if idx in skip:continue
            linked={}
            if (lemma not in ambiguous and lemma in reverse and len(self.genders[lemma])==1
                and len(tags&GENDERS)==1 and not tags & (BLOCK|{'plural','singular','in-plural','in-singular'})):
                linked={tuple(key.split('.')):words for key,words in reverse[lemma].items()}
                if not compatible(lemma,tags,known,linked):continue
            merged={**linked,**known}
            for k in known.keys() & linked.keys():merged[k]=known[k]|linked[k]
            additions={k:(v,'xml:reverse') for k,v in linked.items() if k not in known}
            sg='singular'
            if linked and all((sg,c) in linked for c in ('genitive','dative','instrumental','locative')):
                nom=(sg,'nominative')
                if nom not in merged:additions[nom]=({lemma},'xml:title')
            cat=category(tags)
            if cat and lemma.isalpha():
                for n in NUM.values():
                    table={c:v for (num,c),v in merged.items() if num==n}
                    if not table or len(table)==7:continue
                    if cat=='nonvirile' and (n!='plural' or any(k[0]=='singular' for k in merged)):continue
                    for c,(v,src) in self.complete(lemma,cat,n,table).items():
                        additions.setdefault((n,c),({v},src))
            for (n,c),(words,src) in sorted(additions.items()):
                db.executemany('insert into forms values(?,?,?,?,?,?,?,?)',
                    [(idx,lemma,ed,n,c,w,'',src) for w in sorted(words)])
                stats[src.split(':')[0]+'_cells']+=1

    def complete(self,lemma,cat,n,table):
        proposed=self.predict(lemma,cat,n,table)
        equal=identity(lemma,cat,n,table)
        if any(proposed[c][0]!=v for c,v in equal.items() if c in proposed):return {}
        for c,v in equal.items():
            if self.safe((cat,n,c)):proposed[c]=(v,'identity:'+cat)
        return proposed

def compatible(lemma,tags,known,linked):
    if len(linked)<4 or any(known[k].isdisjoint(linked[k]) for k in known.keys() & linked.keys()):return False
    if any(t.get(('singular','nominative'),{lemma})!={lemma} for t in (known,linked)):return False
    if len({w for words in linked.values() for w in words if w!=lemma})<2:return False
    if any(not w or w in ('?','-','–','—') for words in linked.values() for w in words):return False
    acc=linked.get(('singular','accusative'))
    if acc and 'neuter' in tags and lemma not in acc:return False
    if acc and {'masculine','inanimate'}<=tags and lemma not in acc:return False
    if 'neuter' in tags and linked.get(('singular','vocative'),{lemma})!={lemma}:return False
    return True
