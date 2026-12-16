"""Integration tests: real disposable Git remote, mocked GitHub PR CLI."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import maintenance_review_pr as publisher


class PublicationGitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.remote = root / "remote.git"
        self.work = root / "checkout"
        self.run_git(root, "init", "--bare", str(self.remote))
        self.run_git(root, "init", "-b", "main", str(self.work))
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.com")
        (self.work / "docs").mkdir()
        (self.work / "data").mkdir()
        (self.work / "data/entries.json").write_text("[]\n")
        (self.work / "data/config.json").write_text('{"kind":"billing"}\n')
        (self.work / "README.md").write_text("fixture\n")
        self.git("add", ".")
        self.git("commit", "-m", "main fixture")
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "-u", "origin", "main")
        self.base = self.git("rev-parse", "HEAD")
        self.report = root / "report.json"
        self.prs = []
        self.creates = 0
        self.patches = [
            patch.object(publisher, "ROOT", self.work),
            patch.object(publisher, "load", side_effect=lambda n: json.loads((self.work / "data" / n).read_text())),
            patch.object(publisher, "validate"),
            patch.object(publisher, "command", side_effect=self.command),
            patch.dict(os.environ, {"GITHUB_REPOSITORY": "smresponsibilities/fixture", "GITHUB_SHA": self.base}),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def run_git(cwd, *args):
        p = subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True, timeout=20)
        if p.returncode:
            raise RuntimeError(p.stderr)
        return p.stdout.strip()

    def git(self, *args):
        return self.run_git(self.work, *args)

    def command(self, *args, allow_failure=False):
        if args[0] == "gh":
            if args[1:3] == ("pr", "list"):
                return subprocess.CompletedProcess(args, 0, json.dumps(self.prs), "")
            if args[1:3] == ("pr", "create"):
                self.creates += 1
                self.prs = [{"headRefName": publisher.BRANCH, "state": "OPEN",
                             "headRepositoryOwner": {"login": "smresponsibilities"},
                             "isCrossRepository": False, "author": {"login": "github-actions[bot]"}}]
                return subprocess.CompletedProcess(args, 0, "", "")
            raise AssertionError("Unexpected GitHub mutation")
        self.assertEqual(args[0], "git")
        p = subprocess.run(args, cwd=self.work, text=True, capture_output=True, timeout=20)
        if p.returncode and not allow_failure:
            raise RuntimeError(p.stderr)
        return p

    def make_report(self, digest):
        data = {"base_sha": self.base,
                "catalog_sha256": hashlib.sha256((self.work / "data/entries.json").read_bytes()).hexdigest(),
                "sources": {"https://example.com": {"state": "changed-review", "digest": digest}}}
        self.report.write_text(json.dumps(data))

    def branch_head(self):
        return self.run_git(self.remote, "rev-parse", "refs/heads/" + publisher.BRANCH)

    def test_create_repeat_update_and_preserve_main(self):
        self.make_report("one")
        publisher.publish(self.report)
        head = self.branch_head()
        self.assertEqual(self.creates, 1)
        self.assertEqual(self.run_git(self.remote, "diff", "--name-only", self.base, head),
                         publisher.LEDGER)
        self.git("checkout", "--detach", self.base)
        publisher.publish(self.report)
        self.assertEqual(self.creates, 1)
        self.assertEqual(self.branch_head(), head)
        self.git("checkout", "--detach", self.base)
        self.make_report("two")
        publisher.publish(self.report)
        self.assertNotEqual(self.branch_head(), head)
        self.assertEqual(self.creates, 1)
        ledger = json.loads(self.run_git(self.remote, "show", self.branch_head() + ":" + publisher.LEDGER))
        self.assertEqual(len(ledger), 2)
        self.assertEqual(self.run_git(self.remote, "rev-parse", "refs/heads/main"), self.base)

    def test_closed_and_stale_fail_without_writes(self):
        self.make_report("one")
        self.prs = [{"headRefName": publisher.BRANCH, "state": "CLOSED"}]
        with self.assertRaisesRegex(ValueError, "closed"):
            publisher.publish(self.report)
        self.assertEqual(self.creates, 0)
        self.prs = []
        self.git("commit", "--allow-empty", "-m", "advance main")
        self.git("push", "origin", "main")
        self.git("checkout", "--detach", self.base)
        with self.assertRaisesRegex(ValueError, "Main advanced"):
            publisher.publish(self.report)
        self.assertEqual(self.creates, 0)


    def test_main_advance_preserves_unrelated_editorial_changes(self):
        self.make_report("one")
        publisher.publish(self.report)
        first = self.branch_head()
        self.git("checkout", "main")
        (self.work / "README.md").write_text("editorial change\n")
        self.git("add", "README.md")
        self.git("commit", "-m", "editorial update")
        self.git("push", "origin", "main")
        self.base = self.git("rev-parse", "HEAD")
        with patch.dict(os.environ, {"GITHUB_SHA": self.base}):
            self.make_report("two")
            publisher.publish(self.report)
        self.assertNotEqual(self.branch_head(), first)
        self.assertEqual(self.run_git(self.remote, "show", self.branch_head() + ":README.md"),
                         "editorial change")
        self.assertEqual(self.run_git(self.remote, "diff", "--name-only", self.base, self.branch_head()),
                         publisher.LEDGER)
        self.assertEqual(self.creates, 1)

    def test_retry_after_pr_creation_failure(self):
        self.make_report("one")
        original = self.command
        def fail_create(*args, **kwargs):
            if args[:3] == ("gh", "pr", "create"):
                raise RuntimeError("simulated PR service failure")
            return original(*args, **kwargs)
        with patch.object(publisher, "command", side_effect=fail_create):
            with self.assertRaisesRegex(RuntimeError, "simulated"):
                publisher.publish(self.report)
        first = self.branch_head()
        self.git("checkout", "--detach", self.base)
        publisher.publish(self.report)
        self.assertEqual(self.branch_head(), first)
        self.assertEqual(self.creates, 1)

    def test_ledger_tamper_and_capacity_fail_closed(self):
        from maintenance_publish import merge_ledger, review_records
        rows = review_records([], {"sources": {"https://example.com": {"state": "changed-review", "digest": "one"}}})
        key = next(iter(rows))
        bad = json.loads(json.dumps(rows))
        bad[key]["decision"] = "approved"
        for old, new in ((bad, {}), ({}, bad), ({}, {"0"*64: rows[key]})):
            with self.assertRaisesRegex(ValueError, "ledger entry"):
                merge_ledger(old, new)
        with patch("maintenance_publish.MAX_LEDGER_BYTES", 10):
            with self.assertRaisesRegex(ValueError, "byte limit"):
                merge_ledger({}, rows)


    def test_orphaned_review_recovers_without_new_observation(self):
        self.make_report("one")
        original = self.command
        def fail_create(*args, **kwargs):
            if args[:3] == ("gh", "pr", "create"):
                raise RuntimeError("simulated PR service failure")
            return original(*args, **kwargs)
        with patch.object(publisher, "command", side_effect=fail_create):
            with self.assertRaises(RuntimeError):
                publisher.publish(self.report)
        first = self.branch_head()
        self.git("checkout", "--detach", self.base)
        data = json.loads(self.report.read_text())
        data["sources"] = {}
        self.report.write_text(json.dumps(data))
        publisher.publish(self.report)
        self.assertEqual(self.creates, 1)
        self.assertEqual(self.branch_head(), first)
        self.assertEqual(self.run_git(self.remote, "rev-parse", "refs/heads/main"), self.base)

    def test_unrelated_managed_branch_rejected(self):
        self.git("checkout", "-b", publisher.BRANCH)
        (self.work / "README.md").write_text("unexpected\n")
        self.git("add", "README.md")
        self.git("commit", "--author", "github-actions[bot] <" + publisher.BOT_EMAIL + ">", "-m", publisher.MESSAGE)
        self.git("push", "origin", "HEAD:refs/heads/" + publisher.BRANCH)
        first = self.branch_head()
        self.git("checkout", "--detach", self.base)
        self.make_report("one")
        with self.assertRaisesRegex(ValueError, "unrelated"):
            publisher.publish(self.report)
        self.assertEqual(self.branch_head(), first)
        self.assertEqual(self.creates, 0)
