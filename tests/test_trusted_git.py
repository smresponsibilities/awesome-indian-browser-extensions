"""Real Git fixture tests; no external remotes, contributor code execution or real data writes."""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import trusted_submission as gate
import validate as v
import generate as g


class TrustedGitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        self.config = v.load("config.json")
        self.bootstrap = "required_fields" not in self.config
        self.env = dict(os.environ, GIT_AUTHOR_NAME="Fixture",
                        GIT_AUTHOR_EMAIL="fixture@example.invalid",
                        GIT_COMMITTER_NAME="Fixture",
                        GIT_COMMITTER_EMAIL="fixture@example.invalid",
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.git("init", "-q", "-b", "main")
        (self.repo / "data").mkdir()
        (self.repo / "docs").mkdir()
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts" / "validate.py").write_text("# synthetic base marker\n")
        self.write("data/config.json", json.dumps(self.config))
        self.save_catalog([self.fixture(0)])
        self.base = self.commit("base")

    def fixture(self, i):
        metadata = {k: ("MIT" if k == "license" else 0 if k.startswith("stars_")
                        else "explicit-opt-in" if k == "consent" else "Synthetic only")
                    for k in self.config["metadata_fields"]}
        entry = {"name": f"Synthetic {i:05}", "category": self.config["categories"][0],
                 "url": f"https://example.org/item/{i}", "description": "Synthetic only.",
                 "verified_on": "2020-01-01", "status": "documented", "metadata": metadata,
                 "sources": ["https://example.org/evidence"]}
        if self.bootstrap:
            entry["id"] = f"synthetic-{i}"
        else:
            entry.update(primary_source=f"https://github.com/example/item-{i}",
                         affiliation_source="https://example.org/evidence",
                         affiliation_evidence="Synthetic only")
        return entry

    def git(self, *args, ok=True):
        r = subprocess.run(["git", "-C", str(self.repo), *args], env=self.env,
                           capture_output=True, text=True, timeout=20)
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def write(self, name, content):
        (self.repo / name).write_text(content, encoding="utf-8")

    def save_catalog(self, entries):
        self.write("data/entries.json", json.dumps(entries, indent=2) + "\n")
        self.write("README.md", g.render(entries, self.config))
        if hasattr(g, "render_html"):
            self.write("docs/catalog.html", g.render_html(entries, self.config))

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-qm", message, "--allow-empty")
        return self.git("rev-parse", "HEAD").stdout.strip()

    def assert_rejected(self, head, base=None):
        with self.assertRaises(ValueError):
            gate.review(self.repo, base or self.base, head)

    def test_clean_append(self):
        self.save_catalog([self.fixture(0), self.fixture(1)])
        head = self.commit("append")
        self.assertEqual(gate.review(self.repo, self.base, head),
                         {"status": "catalog-validated", "additions": 1})

    def test_existing_record_cannot_be_changed_or_deleted(self):
        old = self.fixture(0)
        old["description"] = "Changed record."
        for entries in ([old, self.fixture(1)], [self.fixture(1), self.fixture(2)]):
            self.save_catalog(entries)
            self.assert_rejected(self.commit("modified catalog"))

    def test_malicious_code_config_and_workflow_modifications(self):
        self.save_catalog([self.fixture(0), self.fixture(1)])
        self.write("scripts/validate.py", "raise RuntimeError('must never execute')\n")
        self.assert_rejected(self.commit("validator tampering"))
        self.git("checkout", self.base, "--", "scripts/validate.py")
        self.write("data/config.json", "{}")
        self.assert_rejected(self.commit("config tampering"))
        self.git("checkout", self.base, "--", "data/config.json")
        (self.repo / ".github/workflows").mkdir(parents=True)
        self.write(".github/workflows/unsafe.yml", "name: unsafe\n")
        self.assert_rejected(self.commit("workflow tampering"))

    def test_stale_readme_and_invalid_data(self):
        self.write("data/entries.json", json.dumps([self.fixture(0), self.fixture(1)]))
        self.assert_rejected(self.commit("stale"))
        self.write("data/entries.json", '{"x":1,"x":2}')
        self.assert_rejected(self.commit("invalid json"))

    def test_symlink_mode_and_missing_file(self):
        self.save_catalog([self.fixture(0), self.fixture(1)])
        path = self.repo / "README.md"
        path.unlink()
        path.symlink_to("../outside-fixture")
        self.assert_rejected(self.commit("symlink"))
        path.unlink()
        self.assert_rejected(self.commit("missing file"))

    def test_non_catalog_changes_require_maintainer_review(self):
        self.write("scripts/validate.py", "# maintenance change\n")
        self.assertEqual(gate.review(self.repo, self.base, self.commit("maintenance"))["status"],
                         "maintainer-review")

    def test_concurrent_submissions_and_duplicate_after_rebase(self):
        for same in (False, True):
            self.git("switch", "--detach", self.base)
            self.save_catalog([self.fixture(0), self.fixture(1)])
            first = self.commit("first")
            self.git("switch", "--detach", self.base)
            second_entry = self.fixture(2)
            if same:
                second_entry["url"] = self.fixture(1)["url"]
            self.save_catalog([self.fixture(0), second_entry])
            second = self.commit("second")
            self.assertEqual(gate.review(self.repo, self.base, first)["additions"], 1)
            self.assertEqual(gate.review(self.repo, self.base, second)["additions"], 1)
            self.assert_rejected(second, base=first)
            self.git("switch", "--detach", first)
            conflict = self.git("merge", "--no-commit", "--no-ff", second, ok=False)
            self.assertNotEqual(conflict.returncode, 0)
            self.git("merge", "--abort")
            self.assertEqual(self.git("rev-parse", "HEAD").stdout.strip(), first)
            if same:
                # Simulate an incorrect manual resolution that leaves a duplicate.
                self.write("data/entries.json", json.dumps([self.fixture(0), self.fixture(1), second_entry]))
                self.assert_rejected(self.commit("duplicate conflict resolution"), base=first)
            else:
                self.save_catalog([self.fixture(0), self.fixture(1), second_entry])
                self.assertEqual(gate.review(self.repo, first, self.commit("resolved"))["additions"], 1)

    def test_compare_and_swap_rejects_stale_writer(self):
        self.save_catalog([self.fixture(0), self.fixture(1)])
        first = self.commit("first")
        self.git("branch", "submission", self.base)
        self.git("update-ref", "refs/heads/submission", first, self.base)
        self.assertNotEqual(self.git("update-ref", "refs/heads/submission", self.base,
                                     self.base, ok=False).returncode, 0)
        self.assertEqual(self.git("rev-parse", "submission").stdout.strip(), first)

    def test_revision_injection_and_nonancestor(self):
        for bad in ("HEAD", "../outside", "--help", "a" * 39):
            self.assert_rejected(bad)

    def test_nonfinite_json_and_path_allowlist(self):
        for raw in ("1e999", "-1e999", '{"x":NaN}', '{"x":1,"x":2}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                gate.strict_json(raw)
        self.assertEqual(gate.strict_json('{"x":1.5}'), {"x": 1.5})
        for path in ("../outside", "data/../README.md", ":/README.md", "scripts/validate.py"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                gate.blob(self.repo, self.base, path)

    def test_safe_actionable_cli_feedback(self):
        bad = self.fixture(1)
        marker = "UNTRUSTED_SECRET_MARKER"
        bad[marker] = True
        self.write("data/entries.json", json.dumps([self.fixture(0), bad]))
        head = self.commit("malformed entry")
        result = subprocess.run([sys.executable, str(v.ROOT / "scripts/trusted_submission.py"),
                                 "--repo", str(self.repo), "--base", self.base, "--head", head],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 1)
        feedback = json.loads(result.stdout)
        self.assertEqual(feedback["status"], "rejected")
        self.assertEqual(feedback["code"], "TRUST006")
        self.assertIn("scripts/validate.py", feedback["fix"])
        self.assertNotIn(marker, result.stdout + result.stderr)
        self.write("data/entries.json", '{"x":1e999}')
        head = self.commit("nonfinite JSON")
        result = subprocess.run([sys.executable, str(v.ROOT / "scripts/trusted_submission.py"),
                                 "--repo", str(self.repo), "--base", self.base, "--head", head],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["code"], "TRUST001")


if __name__ == "__main__":
    unittest.main()
