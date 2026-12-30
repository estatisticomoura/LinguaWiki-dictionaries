import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gzip
import json
from pathlib import Path
import tempfile
import unittest
import importlib.util

from find_missing_pages import references
from compare_forms_pl import run,run_disk
from shards_to_staging import complete_scope,verify_completed
from recover_pages_from_parts import recover_parts
from sample_xml_pl import digest


class Stage12Tests(unittest.TestCase):
    def test_disk_reference_audit_matches_memory(self):
        with tempfile.TemporaryDirectory() as dir:
            d=Path(dir)
            def row(kind,surface,target,tags,pos):
                return {"form_kind":kind,"surface":surface,"target":target,"tags":tags,"source_pos":pos}
            analyses=[row("noun form","znaniu","znanie",["locative","singular"],"noun"),
                      row("noun form","domu","dom",["locative","singular"],"noun"),
                      row("verb form","robię","robić",["present","first-person","singular"],"verb"),
                      row("verb form","-ł","-ć",["past"],"suffix")]
            s=d/"sidecar";s.write_text(json.dumps({"record_order":0,"analyses":analyses})+"\n")
            g=d/"sgjp.gz"
            with gzip.open(g,"wt",encoding="utf8") as f:
                f.write("#!DICT-ID pl.sgjp.fixture\n#<COPYRIGHT>\nfixture\n#</COPYRIGHT>\n")
                f.write("znaniu\tznać:Vi\tger:sg:dat.loc:n:imperf:aff\t\t\n")
                f.write("domu\tdom:1\tsubst:sg:gen.loc:m3\t\t\n")
                f.write("domu\tdom:2\tsubst:sg:loc:m3\t\tarchaic\n")
                f.write("robię\trobić\tfin:sg:pri:imperf\n")
            l=d/"lexical.jsonl"
            noun={"lang_code":"pl","word":"znanie","pos":"noun","senses":[{"tags":["noun-from-verb"],"form_of":[{"word":"znać"}]}]}
            l.write_text(json.dumps(noun)+"\n")
            a=run(s,g,d/"ram",d/"ram.json",l)
            b=run_disk(s,g,d/"disk",d/"disk.json",d/"index",l)
            self.assertEqual(a,b)
            self.assertEqual((d/"ram").read_bytes(),(d/"disk").read_bytes())
            self.assertEqual(a["counts"]["derived_noun_paradigm_corroborated"],1)
            self.assertEqual(a["multiple_reference_ids"],1)
            # Duplicate lexical records invalidate the bridge, even if equal.
            l.write_text((json.dumps(noun)+"\n")*2)
            c=run_disk(s,g,d/"disk2",d/"disk2.json",d/"index2",l)
            self.assertEqual(c["explicit_verbal_noun_bridges"],{})

    def test_reference_scoping_and_conservative_parser(self):
        body="""==English==
===Noun===
# {{tcl|pl|wrong|id=Q0}}
==Polish==
===Etymology 1===
====Proper noun====
# {{tcl|pl|Abkhazia|id=Q31354462}}
#: {{tcl|pl|example|id=x}}
# {{transclude sense|pl|Abrahamite|id=18th century|lb=religion}}
# {{tcl|pl|nested|id={{x}}}}
# {{tcl|pl|bad|id=1|id=2}}
==Spanish==
# {{tcl|pl|wrong2|id=3}}
"""
        r,u=references(body)
        self.assertEqual([x["target"] for x in r],["Abkhazia","Abrahamite"])
        self.assertEqual(r[0]["pos_hint"],"name")
        self.assertEqual(r[1]["parameters"]["lb"],"religion")
        self.assertEqual(u,3)
        a,b=references("==Polish==\n===Noun===\n# {{tcl|pl|+|id=q}}","Palermo")
        self.assertEqual(a[0]["target"],"Palermo")
        self.assertEqual(b,0)

    def test_recover_verified_parts_and_resume(self):
        import bz2
        with tempfile.TemporaryDirectory() as dir:
            d=Path(dir);source=d/"sources";source.mkdir()
            part1=source/"part1.bz2";part2=source/"part2.bz2"
            def xml(title):
                return bz2.compress(f"<mediawiki><page><title>{title}</title><ns>0</ns><revision><id>10</id><text>source</text></revision></page></mediawiki>".encode())
            part1.write_bytes(xml("Abkhazia"));part2.write_bytes(xml("Abyssinia"))
            manifest=d/"manifest.json"
            manifest.write_text(json.dumps({"edition":"en","source_parts":[{"source_file":p.name,"source_sha256":digest(p)} for p in (part1,part2)]}))
            targets=d/"targets.json";targets.write_text(json.dumps({"Abkhazia":["Abchazja"],"Abyssinia":["Abisynia"]}))
            data=part2.read_bytes();part2.unlink()
            a=recover_parts(manifest,targets,source,d/"work")
            self.assertEqual(a["recovered"],1)
            self.assertEqual(a["original_parts_unavailable"],["part2.bz2"])
            part2.write_bytes(data)
            b=recover_parts(manifest,targets,source,d/"work")
            self.assertEqual(b["recovered"],2)
            self.assertEqual(b["affected_polish_pages"],["Abchazja","Abisynia"])
            self.assertEqual(b,recover_parts(manifest,targets,source,d/"work"))
            (d/"work"/"part1.bz2"/"fragment.bz2").write_bytes(b"broken")
            with self.assertRaises(ValueError):recover_parts(manifest,targets,source,d/"work")

    def test_only_orphan_similar_hatnote_is_normalized(self):
        from retry_empty_pages import normalize
        marker="'"*3
        body=marker+"{{podobne|zápis}}\n== zapis ({{język polski}}) ==\n{{znaczenia}}"
        self.assertEqual(normalize(body),body[3:])
        for ordinary in (body[3:],body.replace("podobne","inne"),body.replace("}}\n==","}}"+marker+"\n==",1)):
            self.assertEqual(normalize(ordinary),ordinary)

    def test_checksum_list_rejects_mixed_dates_and_gaps(self):
        from dumps_to_staging import selected_parts
        with tempfile.TemporaryDirectory() as dir:
            p=Path(dir)/"sha1sums"
            sha="a"*40
            def line(date,span):
                return f"{sha}  enwiktionary-{date}-pages-articles-multistream1.xml-{span}.bz2"
            p.write_text(line("20261201","p1p5")+"\n"+line("20261201","p6p10"))
            self.assertEqual(len(selected_parts(p)),2)
            p.write_text(line("20261201","p1p5")+"\n"+line("20261201","p7p10"))
            with self.assertRaises(ValueError):selected_parts(p)
            p.write_text(line("20261201","p1p5")+"\n"+line("20261202","p6p10"))
            with self.assertRaises(ValueError):selected_parts(p)

    @unittest.skipUnless(importlib.util.find_spec("wiktextract"),"pinned extraction environment needed")
    def test_prepare_from_original_dumps_and_resume(self):
        from test_polish_direct_stage8 import xml_content
        from dumps_to_staging import command
        import hashlib,sqlite3
        with tempfile.TemporaryDirectory() as dir:
            d=Path(dir)
            pl=d/"pl.bz2";pl.write_bytes(xml_content([("dom",0,"== dom ({{język polski}}) ==\n{{znaczenia}}\n: (1.1) budynek")]))
            en=[("enwiktionary-20261201-pages-articles-multistream1.xml-p1p5.bz2",[("Abchazja",0,"==Polish==\n===Proper noun===\n# {{tcl|pl|Abkhazia|id=Q31354462}}")]),
                ("enwiktionary-20261201-pages-articles-multistream1.xml-p6p10.bz2",[("Abkhazia",0,"==English==\n===Proper noun===\n# A place.")])]
            for name,pages in en:(d/name).write_bytes(xml_content(pages))
            sums=d/"sha1sums";sums.write_text("\n".join(hashlib.sha1((d/n).read_bytes()).hexdigest()+"  "+n for n,_ in en))
            g=d/"sgjp.gz";g.write_bytes(gzip.compress(b"fixture"))
            args=(pl,hashlib.sha1(pl.read_bytes()).hexdigest(),d,sums,g,d/"work",1,400,True)
            a=command(*args)
            path=Path(a["en"])
            self.assertEqual(a["repair"]["recovery"]["recovered"],1)
            self.assertEqual(json.loads((path/"titles.json").read_text()),["Abchazja"])
            with sqlite3.connect(path/"wtp.sqlite") as db:
                self.assertEqual(db.execute("SELECT count(*) FROM pages WHERE title='Abkhazia' AND namespace_id=0").fetchone()[0],1)
            self.assertEqual(command(*args),a)

    def test_full_scope_and_checkpoint_gate(self):
        r={"completed_indices":[0,1],"total_shards":2,"statuses":{"ok":5}}
        p={"sample_only":False,"candidate_count":5}
        self.assertTrue(complete_scope(r,p))
        self.assertFalse(complete_scope(r,{**p,"sample_only":True}))
        self.assertFalse(complete_scope({**r,"completed_indices":[0]},p))
        with tempfile.TemporaryDirectory() as dir:
            d=Path(dir);(d/"checkpoint.json").write_text(json.dumps({"signature":"abc","outputs":{}}))
            with self.assertRaises(ValueError):verify_completed(d,"abc")


if __name__=="__main__":unittest.main()
