"""Offline discovery and refresh trust-boundary checks."""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import refresh_contributors as r
from contributor_feedback import Unavailable

REPO, BASE, HEAD = "example/catalog", "a"*40, "b"*40


def pr(number=1):
    return {"number": number, "state": "open", "base": {"ref": "main", "sha": BASE,
            "repo": {"full_name": REPO}}, "head": {"sha": HEAD}, "title": "ignored untrusted content"}


class Fake:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.advance = False
        self.branch_reads = 0

    def request(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method != "GET" or body is not None:
            raise AssertionError("Discovery attempted a write")
        if path.endswith("/branches/main"):
            self.branch_reads += 1
            return {"name": "main", "commit": {"sha": "c"*40 if self.advance and self.branch_reads > 1 else BASE}}
        if path.endswith("/pulls?state=open&base=main&per_page=51&page=1"):
            return copy.deepcopy(self.rows)
        raise AssertionError("Unexpected endpoint")


class RefreshTests(unittest.TestCase):
    def test_empty_and_sorted_fixed_matrix(self):
        self.assertEqual(r.discover(Fake([]), REPO, BASE), {"include": []})
        rows = r.discover(Fake([pr(8), pr(2)]), REPO, BASE)["include"]
        self.assertEqual(rows, [{"number": n, "base": BASE, "head": HEAD} for n in (2, 8)])

    def test_limit_and_duplicate(self):
        self.assertEqual(len(r.discover(Fake([pr(i) for i in range(1, 51)]), REPO, BASE)["include"]), 50)
        for rows in ([pr(i) for i in range(1, 52)], [pr(), pr()]):
            with self.assertRaises(Unavailable):
                r.discover(Fake(rows), REPO, BASE)

    def test_malformed_closed_wrong_base_or_repo(self):
        for mutate in (lambda p: p.update(number=True), lambda p: p.update(state="closed"),
                       lambda p: p["base"].update(ref="other"), lambda p: p["base"].update(sha="invalid"),
                       lambda p: p["base"]["repo"].update(full_name="other/catalog"),
                       lambda p: p["head"].update(sha="--help"), lambda p: p.update(head=None)):
            row = pr()
            mutate(row)
            with self.assertRaises(Unavailable):
                r.discover(Fake([row]), REPO, BASE)

    def test_stale_pr_does_not_block_current_pr(self):
        stale = pr(7)
        stale["base"]["sha"] = "c"*40
        deferred = []
        self.assertEqual(r.discover(Fake([stale, pr(8)]), REPO, BASE, deferred),
                         {"include": [{"number": 8, "base": BASE, "head": HEAD}]})
        self.assertEqual(deferred, [7])
        self.assertEqual(r.discover(Fake([stale]), REPO, BASE), {"include": []})

    def test_main_change_after_listing(self):
        api = Fake([pr()])
        api.advance = True
        with self.assertRaisesRegex(Unavailable, "Main advanced"):
            r.discover(api, REPO, BASE)

    def test_workflow_separation_and_bounded_matrix(self):
        text = (ROOT / ".github/workflows/refresh-contributors.yml").read_text()
        discovery, caller = text.split("\n  refresh:\n")
        self.assertIn("pull-requests: read", discovery)
        self.assertNotIn("pull-requests: write", discovery)
        self.assertIn("branches: [main]", discovery)
        self.assertIn("max-parallel: 4", caller)
        self.assertIn("fail-fast: false", caller)
        self.assertIn("uses: ./.github/workflows/trusted-contributor.yml", caller)
        self.assertNotIn("secrets: inherit", caller)
        shared = (ROOT / ".github/workflows/trusted-contributor.yml").read_text()
        review, feedback = shared.split("\n  feedback:\n")
        self.assertIn("workflow_call:", review)
        self.assertIn("inputs.pr_number", review)
        self.assertNotIn("pull-requests: write", review)
        self.assertNotIn("GITHUB_TOKEN:", review)
        self.assertNotIn("git fetch", feedback)
        self.assertIn("pull-requests: write", feedback)
        print("REFRESH_MOCK: bounded discovery, stale main, fixed matrix and separate write permissions verified")


    def test_checkout_anchored_to_trusted_event_revision(self):
        text = (ROOT / ".github/workflows/trusted-contributor.yml").read_text()
        review, feedback = text.split("\n  feedback:\n")
        for job in (review, feedback):
            self.assertIn("ref: ${{ github.sha }}", job)
            self.assertNotIn("ref: ${{ inputs.", job)
            self.assertIn("github.ref == 'refs/heads/main'", job)
            self.assertNotIn("github.event.pull_request", job)
            self.assertNotIn("pull_request_target", job)
            self.assertIn("inputs.base_sha == github.sha", job)
            self.assertIn("github.event_name == 'push'", job)
            self.assertIn("github.event_name == 'workflow_dispatch'", job)
            self.assertIn('test "$(git rev-parse HEAD)" = "$BASE_SHA"', job)
        self.assertIn("github.event_name == 'schedule'", review)
        self.assertNotIn("github.event_name == 'schedule'", feedback)
        refresh = (ROOT / ".github/workflows/refresh-contributors.yml").read_text()
        self.assertIn("  schedule:\n", refresh)
        self.assertNotIn("pull_request_target:", refresh)
        self.assertIn('test "$(git show -s --format=%P "$merge_sha")" = "$BASE_SHA $HEAD_SHA"', review)


if __name__ == "__main__":
    unittest.main()
