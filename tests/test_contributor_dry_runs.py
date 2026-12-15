"""Offline contributor dry runs: synthetic inputs, actual config, no catalog writes or network."""
import copy
import json
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import validate as v
import generate as g


class ContributorDryRuns(unittest.TestCase):
    def setUp(self):
        self.config = v.load("config.json")
        self.bootstrap = "required_fields" not in self.config

    def fixture(self, i=0):
        category = self.config["categories"][i % len(self.config["categories"])]
        metadata = {k: ("MIT" if k == "license" else
                        0 if k.startswith("stars_") else
                        "explicit-opt-in" if k == "consent" else "Synthetic evidence")
                    for k in self.config["metadata_fields"]}
        entry = {"name": f"Synthetic item {i:06d}", "category": category,
                 "url": f"https://example.org/items/{i}",
                 "description": "Synthetic dry run only.",
                 "verified_on": "2020-02-29", "status": "documented",
                 "metadata": metadata, "sources": ["https://example.org/evidence"]}
        if self.bootstrap:
            entry["id"] = f"synthetic-{i}"
        else:
            entry.update(primary_source=f"https://github.com/example/item-{i}",
                         affiliation_source="https://example.org/affiliation",
                         affiliation_evidence="Synthetic evidence; not real affiliation")
        return entry

    def test_seeded_valid_and_invalid_submissions(self):
        mutations = [
            ("name", ""), ("name", None), ("description", "line\nbreak"),
            ("description", "hidden\u202echaracter"), ("category", "unlisted-category"),
            ("url", "http://example.org/item"), ("url", "https://127.0.0.1/item"),
            ("url", "https://[::1]/item"), ("url", "https://user@example.org/item"),
            ("url", "https://example.org:8443/item"),
            ("url", "https://example.org/%2e%2e/item"),
            ("url", "https://example.org/item?q=1"),
            ("url", "https://example.org/item#fragment"),
            ("url", "https://example.org/%zz"),
            ("url", "https://2130706433/item"),
            ("verified_on", "2023-02-29"), ("verified_on", "9999-01-01"),
            ("verified_on", "2020-2-9"), ("status", "candidate"),
            ("metadata", []), ("metadata", {}), ("sources", []),
            ("sources", ["https://localhost/item"]), ("sources", "not-an-array"),
            ("unexpected", True)]
        count = 0
        for seed in (17, 101, 2718, 65537):
            rng = random.Random(seed)
            for i in range(120):
                entry = self.fixture(rng.randrange(100000))
                self.assertEqual(v.validate([entry], self.config), 1)
                key, value = mutations[i % len(mutations)]
                invalid = copy.deepcopy(entry)
                invalid[key] = value
                with self.subTest(seed=seed, index=i, field=key):
                    with self.assertRaises(ValueError):
                        v.validate([invalid], self.config)
                    with self.assertRaises(ValueError):
                        g.render([invalid], self.config)
                count += 1
        print(f"DRY_RUN seeded cases={count}; valid controls={count}; invalid validator and generator checks={count*2}")

    def test_every_required_field_missing(self):
        required = set(self.fixture()) - (set() if self.bootstrap else {"sources"})
        for key in sorted(required):
            entry = self.fixture()
            del entry[key]
            with self.subTest(field=key), self.assertRaises(ValueError):
                v.validate([entry], self.config)

    def test_duplicates_and_canonical_aliases(self):
        for alias in ("https://GITHUB.com:443/Example/Fixture.git/",
                      "https://github.com/example/fixture",
                      "https://github.com/example/%66ixture"):
            one, two = self.fixture(1), self.fixture(2)
            one["url"] = "https://github.com/example/fixture"
            two["url"] = alias
            with self.subTest(alias=alias), self.assertRaises(ValueError):
                v.validate([one, two], self.config)
        one, two = self.fixture(1), self.fixture(2)
        two["name"] = "  Ｓynthetic ITEM 000001  "
        with self.assertRaises(ValueError):
            v.validate([one, two], self.config)
        if self.bootstrap:
            two = self.fixture(2)
            two["id"] = one["id"]
            with self.assertRaises(ValueError):
                v.validate([one, two], self.config)

    def test_strict_json_loader(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "data").mkdir()
            path = root / "data" / "fixture.json"
            with patch.object(v, "ROOT", root):
                for raw in ('{"key":1,"key":2}', '{"x":NaN}', '{"x":Infinity}', '{"x":-Infinity}', '{"x":'):
                    path.write_text(raw, encoding="utf-8")
                    with self.subTest(raw=raw), self.assertRaises(ValueError):
                        v.load("fixture.json")
                path.write_text('{"ok":[]}', encoding="utf-8")
                self.assertEqual(v.load("fixture.json"), {"ok":[]})

    def test_growth_and_deterministic_render(self):
        for size in (0, 1, 10, 100, 1000, 10000):
            entries = [self.fixture(i) for i in range(size)]
            shuffled = entries[:]
            random.Random(20261215).shuffle(shuffled)
            with self.subTest(size=size):
                self.assertEqual(v.validate(entries, self.config), size)
                self.assertEqual(g.render(entries, self.config), g.render(shuffled, self.config))
                if hasattr(g, "render_html"):
                    self.assertEqual(g.render_html(entries, self.config), g.render_html(shuffled, self.config))
                if size > 1:
                    bad = copy.deepcopy(entries[-1])
                    bad["url"] = entries[0]["url"]
                    with self.assertRaises(ValueError):
                        v.validate(entries[:-1] + [bad], self.config)
        print("DRY_RUN scale=0,1,10,100,1000,10000; deterministic output and late duplicates checked")

    def test_stale_generated_output_in_temporary_checkout(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for directory in ("scripts", "data", "docs"):
                (root / directory).mkdir()
            for name in ("validate.py", "generate.py"):
                shutil.copyfile(v.ROOT / "scripts" / name, root / "scripts" / name)
            for name, value in (("entries.json", [self.fixture()]), ("config.json", self.config)):
                (root / "data" / name).write_text(json.dumps(value), encoding="utf-8")
            def run(*args):
                return subprocess.run([sys.executable, str(root / "scripts" / "generate.py"), *args],
                                      cwd=root, capture_output=True, text=True, timeout=20)
            self.assertEqual(run().returncode, 0)
            self.assertEqual(run("--check").returncode, 0)
            (root / "README.md").write_text("stale", encoding="utf-8")
            self.assertNotEqual(run("--check").returncode, 0)
            self.assertEqual(run().returncode, 0)
            self.assertEqual(run("--check").returncode, 0)
            if hasattr(g, "render_html"):
                (root / "docs" / "catalog.html").write_text("stale", encoding="utf-8")
                self.assertNotEqual(run("--check").returncode, 0)

    def test_notification_and_unreviewed_link_text(self):
        for value in ("@synthetic-user", "See #123", "Visit https://example.org",
                      "See www.example.org"):
            entry = self.fixture()
            entry["description"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                v.validate([entry], self.config)

    def test_domain_policy_boundaries(self):
        kind = self.config["kind"]
        if kind == "resumes":
            entry = self.fixture()
            for consent in ("unknown", "implicit", "revoked"):
                entry["metadata"]["consent"] = consent
                with self.subTest(consent=consent), self.assertRaises(ValueError):
                    v.validate([entry], self.config)
        elif kind == "underrated":
            entry = self.fixture()
            entry["metadata"].update(stars_at_admission=99, stars_observed=99)
            self.assertEqual(v.validate([entry], self.config), 1)
            entry["metadata"]["stars_observed"] = 100
            with self.assertRaises(ValueError):
                v.validate([entry], self.config)
            entry["status"] = "graduated"
            self.assertEqual(v.validate([entry], self.config), 1)
            entry["metadata"]["stars_at_admission"] = 100
            with self.assertRaises(ValueError):
                v.validate([entry], self.config)
        else:
            entry = self.fixture()
            entry["status"] = "graduated"
            with self.assertRaises(ValueError):
                v.validate([entry], self.config)


if __name__ == "__main__":
    unittest.main()
