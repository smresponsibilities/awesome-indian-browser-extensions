"""Adversarial fixture-only dry runs; no real entries, network or submissions."""
import copy
import json
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from validate import load, validate, canonical, unique, reject
from generate import render, render_html

class AdversarialBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.config=load("config.json")
        self.entry={"id":"fixture-one","name":"Fixture one","category":self.config["categories"][0],
                    "url":"https://github.com/example/fixture","description":"Synthetic only.",
                    "sources":["https://example.org/evidence?lang=en"],"verified_on":"2020-01-01",
                    "status":"documented","metadata":{k:"unknown" for k in self.config["metadata_fields"]}}
        if self.config["kind"]=="resumes":
            self.entry["metadata"]["consent"]="explicit-opt-in"
    def test_valid_fixture(self):
        self.assertEqual(validate([self.entry],self.config),1)
    def test_unsafe_urls(self):
        for url in ("https://127.0.0.1/a","https://[::1]/a","https://localhost/a",
                    "https://2130706433/a","https://example.org/%2e%2e/a",
                    "https://example.org/a?","https://example.org/a#",
                    "https://example.org/a>","https://@example.org","https://example.org/a%ZZ"):
            with self.subTest(url=url):
                with self.assertRaises(ValueError): canonical(url)
    def test_duplicate_canonical_aliases(self):
        other=copy.deepcopy(self.entry)
        other.update(id="fixture-two",name="Fixture two",url="https://GITHUB.com:443/Example/Fixture.git/")
        with self.assertRaises(ValueError): validate([self.entry,other],self.config)
    def test_duplicate_identity(self):
        other=copy.deepcopy(self.entry)
        other.update(id="fixture-two",name=" Ｆixture   ONE ",url="https://example.org/other")
        with self.assertRaises(ValueError): validate([self.entry,other],self.config)
    def test_evidence_unsafe(self):
        for url in ("https://user@example.org","https://10.0.0.1","https://example.org:8443"):
            with self.subTest(url=url):
                self.entry["sources"]=[url]
                with self.assertRaises(ValueError): validate([self.entry],self.config)
    def test_control_and_bidi_injection(self):
        for bad in ("before\u202eafter","before\u0000after","before\nafter"):
            with self.subTest(bad=bad):
                self.entry["description"]=bad
                with self.assertRaises(ValueError): validate([self.entry],self.config)
    def test_metadata_and_held_status(self):
        other=copy.deepcopy(self.entry);other["metadata"]["unexpected"]="fake"
        with self.assertRaises(ValueError): validate([other],self.config)
        self.entry["status"]="candidate"
        with self.assertRaises(ValueError): validate([self.entry],self.config)
    def test_duplicate_json_keys(self):
        for bad in ('{"a":1,"a":2}','{"a":NaN}','{"a":Infinity}'):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError): json.loads(bad,object_pairs_hook=unique,parse_constant=reject)
    def test_deterministic_nonempty_outputs(self):
        other=copy.deepcopy(self.entry)
        other.update(id="fixture-two",name="Fixture two",url="https://example.org/other")
        for fn in (render,render_html):
            self.assertEqual(fn([self.entry,other],self.config),fn([other,self.entry],self.config))
    def test_render_script_as_text(self):
        self.entry["description"]="<script>alert(1)</script>"
        self.assertIn("&lt;script&gt;",render_html([self.entry],self.config))
        self.assertNotIn("<script>alert(1)</script>",render_html([self.entry],self.config))
        self.assertNotIn("<script>alert(1)</script>",render([self.entry],self.config))
    def test_empty_catalog_not_launch_ready(self):
        self.assertIn("not a launch-ready directory",render([],self.config))
    def test_resume_consent_not_inferred(self):
        if self.config["kind"]=="resumes":
            for consent in ("unknown","public","implicit","yes"):
                with self.subTest(consent=consent):
                    self.entry["metadata"]["consent"]=consent
                    with self.assertRaises(ValueError): validate([self.entry],self.config)
        else:
            self.assertEqual(validate([self.entry],self.config),1)

if __name__=="__main__": unittest.main()
