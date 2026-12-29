import unittest
from build_polish_supplement import consensus, ger_vocatives, validated_reverse, verbal_evidence

class VocativeTest(unittest.TestCase):
    def setUp(self):
        rows=[]
        for number,forms in [('sg','czytanie czytania czytaniu czytaniem czytaniu'),
                             ('pl','czytania czytań czytaniom czytaniami czytaniach')]:
            for case,word in zip('nom.acc gen dat inst loc'.split(),forms.split()):
                rows.append((word,f'ger:{number}:{case}:n:imperf:aff',['','']))
        self.entry=dict(kind='ger',identifier='czytać',rows=rows)
        self.sg=('singular','vocative')
        self.pl=('plural','vocative')

    def apply_rule(self,observed=None):
        return ger_vocatives('czytanie',self.entry,observed or {},{self.sg,self.pl})

    def test_number_and_source(self):
        result=self.apply_rule()
        self.assertEqual(result[self.sg],{('czytanie','','rule:ger-voc:czytać')})
        self.assertEqual(result[self.pl],{('czytania','','rule:ger-voc:czytać')})

    def test_variant_not_overwritten(self):
        self.assertFalse(self.apply_rule({('plural','nominative'):{'czytania','other'}}))

    def test_missing_reference(self):
        self.entry['rows'].pop()
        self.assertFalse(self.apply_rule())

    def test_verbal_source(self):
        def match(verb,reverse):
            return verbal_evidence('czytanie', self.entry, {'neuter'},
                                   ['rzecz. odczas. od '+verb], reverse)
        self.assertEqual(len(match('czytać',{})),14)
        self.assertFalse(match('pisać',{}))
        self.assertFalse(match('czytać',{'plural.genitive':{'other'}}))

    def test_ordinary_noun(self):
        self.entry['kind']='subst'
        self.assertFalse(self.apply_rule())

class ReverseTest(unittest.TestCase):
    def test_reverse_checks(self):
        rows=[]
        for n,words in [('sg','stół stołu stołowi stół stołem stole stole'),
                        ('pl','stoły stołów stołom stoły stołami stołach stoły')]:
            for c,w in zip('nom gen dat acc inst loc voc'.split(),words.split()):
                rows.append((w,f'subst:{n}:{c}:m3',['','']))
        tags={'masculine','inanimate'}
        rev={'plural.nominative':{'stoły'},'singular.instrumental':{'stołem'}}
        self.assertEqual(len(validated_reverse('stół',tags,rev,rows)),14)
        self.assertFalse(validated_reverse('stół',tags,rev,rows[:-1]))
        self.assertFalse(validated_reverse('stół',{'feminine'},rev,rows))
        self.assertFalse(validated_reverse('stół',tags|{'plural-only'},rev,rows))
        self.assertFalse(validated_reverse('stół',tags,{'plural.nominative':{'stoły'}},rows))
        self.assertEqual(len(validated_reverse('stół',tags,{},rows,direct=True)),14)
        self.assertFalse(validated_reverse('stół',set(),{},rows,direct=True))
        self.assertFalse(validated_reverse('stół',{'masculine','personal'}, {},rows,direct=True))
        self.assertFalse(validated_reverse('stół',tags,{},rows[:-1],direct=True))
        self.assertFalse(validated_reverse('stół',tags|{'singular-only'},{},rows,direct=True))
        self.assertFalse(validated_reverse('stoł',tags,{},rows,direct=True))
        first=dict(identifier='stół',kind='subst',rows=rows)
        second=dict(identifier='stół:2',kind='subst',rows=rows[:-1]+[('other',rows[-1][1],[])])
        self.assertFalse(consensus('stół',tags,{},[first,second]))
        self.assertEqual(len(consensus('stół',tags,{},[first,first])),14)
        self.assertFalse(consensus('stół',tags,{},[first],{'plural.vocative':{'other'}}))
        rev['plural.nominative'].add('other')
        self.assertFalse(validated_reverse('stół',tags,rev,rows,direct=True))
        self.assertFalse(validated_reverse('stół',tags,rev,rows))

class FamilyTest(unittest.TestCase):
    def test_gender_and_number(self):
        from polish_families import category,identity
        self.assertIsNone(category({'masculine','inanimate','animate'}))
        self.assertIsNone(category({'neuter','plural-only'}))
        self.assertIsNone(category({'neuter','feminine'}))
        self.assertFalse(identity('czytanie','neuter','plural',{}))

    def test_negative_witness(self):
        from polish_families import Families
        families=Families()
        key=('neuter','singular','vocative')
        families.checks[key][True]=100
        self.assertTrue(families.safe(key))
        families.checks[key][False]=1
        self.assertFalse(families.safe(key))

    def test_conflicting_reverse(self):
        from polish_families import compatible
        links={('singular',c):{w} for c,w in zip(['genitive','dative','instrumental','locative'],
            ['stołu','stołowi','stołem','stole'])}
        self.assertTrue(compatible('stół',{'masculine','inanimate'},{},links))
        self.assertFalse(compatible('stół',{'masculine','inanimate'},{('singular','genitive'):{'other'}},links))
        links['singular','accusative']={'stołu'}
        self.assertFalse(compatible('stół',{'masculine','inanimate'},{},links))

    def test_witnessed_suffix(self):
        from polish_families import Families
        a=Families()
        a.rules['neuter','singular','nie']=('nie','nia','niu','nie','niem','niu','nie')
        cells={'genitive':{'czytania'},'dative':{'czytaniu'},'instrumental':{'czytaniem'}}
        self.assertEqual(a.predict('czytanie','neuter','singular',cells)['nominative'][0],'czytanie')
        self.assertFalse(a.predict('czytanie','neuter','plural',cells))
        self.assertFalse(a.predict('czytanie','neuter','singular',dict(cells,dative={'other'})))

class ReferenceTest(unittest.TestCase):
    def setUp(self):
        self.tags={'masculine','inanimate'}
        self.rows=[(word,'stół',f'subst:{n}:{c}:m3','nazwa_pospolita','')
            for n,words in [('sg','stół stołu stołowi stół stołem stole stole'),
                            ('pl','stoły stołów stołom stoły stołami stołach stoły')]
            for c,word in zip('nom gen dat acc inst loc voc'.split(),words.split())]

    def test_source_disagreement(self):
        from polish_references import agree
        other=list(self.rows)
        other[1]=('other',*other[1][1:])
        missing=agree('stół',self.tags,{},[self.rows,other])
        self.assertEqual(len(missing),13)
        self.assertNotIn(('singular','genitive'),missing)

    def test_usage_and_variants(self):
        from polish_references import agree
        rows=self.rows+[('variant',*self.rows[1][1:-1],'daw.')]
        missing=agree('stół',self.tags,{},[rows,rows])
        self.assertEqual(missing['singular','genitive'],{('stołu',''),('variant','daw.')})

    def test_incompatible_tags(self):
        from polish_references import agree
        for tags in ({'neuter'},{'masculine','animate'},self.tags|{'singular-only'},
                     self.tags|{'plural-only'},self.tags|{'indeclinable'}):
            self.assertFalse(agree('stół',tags,{},[self.rows]))

    def test_observation_veto(self):
        from polish_references import agree
        k=('singular','instrumental')
        self.assertFalse(agree('stół',self.tags,{k:{'other'}},[self.rows]))
        self.assertNotIn(k,agree('stół',self.tags,{k:{'stołem'}},[self.rows]))

if __name__=='__main__':unittest.main()
