import copy
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from validate import load, validate, canonical
from generate import render, render_html

class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.config=load("config.json")
        self.entry={"id":"test-item","name":"Test item","category":self.config["categories"][0],"url":"https://example.org/project","description":"Synthetic test fixture.","sources":["https://example.org/evidence"],"verified_on":"2020-01-01","status":"documented","metadata":{k:"unknown" for k in self.config["metadata_fields"]}}
        if self.config["kind"]=="resumes":
            self.entry["metadata"]["consent"]="explicit-opt-in"
    def test_real_catalog(self):
        entries=load("entries.json")
        self.assertEqual(validate(entries,self.config),len(entries))
    def test_valid_fixture(self):
        self.assertEqual(validate([self.entry],self.config),1)
    def test_duplicate(self):
        with self.assertRaises(ValueError):
            validate([self.entry,self.entry],self.config)
    def test_unsafe_urls(self):
        for u in ("http://example.org","https://u@example.org","https://example.org:123","https://example.org/#x"):
            with self.assertRaises(ValueError): canonical(u)
    def test_held_future_and_missing(self):
        for k,v in (("status","held"),("verified_on","2999-01-01"),("sources",[]),("metadata",{})):
            e=copy.deepcopy(self.entry);e[k]=v
            with self.assertRaises(ValueError): validate([e],self.config)
    def test_render_escaped_and_deterministic(self):
        self.entry["description"]="<script>alert(1)</script>"
        self.assertIn("&lt;script&gt;",render_html([self.entry],self.config))
        self.assertEqual(render([],self.config),render([],self.config))
    def test_consent(self):
        if self.config["kind"]=="resumes":
            self.entry["metadata"]["consent"]="unknown"
            with self.assertRaises(ValueError): validate([self.entry],self.config)
