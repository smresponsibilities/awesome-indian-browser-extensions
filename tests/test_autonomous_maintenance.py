import copy
import json
import sys
import unittest
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from autonomous_maintenance import Monitor, objective, repo_key, rotate, build_report
from maintenance_adapters import adapter, parse_metadata
from maintenance_publish import review_records, merge_ledger, apply_stars
from maintenance_review_pr import classify_prs, BRANCH
from unittest.mock import patch


class MaintenanceTests(unittest.TestCase):
    def test_identity(self):
        self.assertEqual(repo_key("https://github.com/Owner/Repo.git"), "owner/repo")
        for url in ("https://github.com/a/b/issues/1", "https://github.com@evil.com/a/b",
                    "https://github.com/a/..", "http://github.com/a/b"):
            self.assertIsNone(repo_key(url))

    def test_graduation_and_immutability(self):
        entry = {"url": "https://github.com/a/b", "status": "documented",
                 "metadata": {"stars_at_admission": 12, "stars_observed": 99, "license": "MIT"}}
        info = {"full_name": "a/b", "stargazers_count": 100, "license": "MIT",
                "archived": False, "disabled": False}
        original = copy.deepcopy(entry)
        self.assertEqual(objective(entry, "a/b", info)["status"], "graduated")
        self.assertEqual(objective(entry, "a/b", info)["stars_at_admission"], 12)
        self.assertEqual(entry, original)
        self.assertIsNone(objective(entry, "a/b", dict(info, license="NOASSERTION")))
        self.assertIsNone(objective(entry, "a/b", dict(info, full_name="c/d")))
        self.assertIsNone(objective(entry, "a/b", dict(info, archived=True)))
        self.assertIsNone(objective(entry, "a/b", None))
        entry["status"] = "graduated"
        self.assertEqual(objective(entry, "a/b", dict(info, stargazers_count=98))["status"], "graduated")

    def test_conditional_and_failure(self):
        calls = []
        responses = iter([(200, '"one"', b"abc"), (304, None, None), (429, None, None),
                          (200, '"two"', b"changed")])
        def fetch(url, headers):
            calls.append(headers)
            return next(responses)
        mon = Monitor({}, fetch=fetch)
        url = "https://example.com/docs"
        self.assertEqual(mon.get(url)[0]["state"], "baseline")
        self.assertEqual(mon.get(url)[0]["state"], "unchanged")
        self.assertEqual(calls[1]["If-None-Match"], '"one"')
        self.assertEqual(mon.get(url)[0]["state"], "unavailable")
        self.assertEqual(mon.get(url)[0]["state"], "changed-review")
        self.assertNotIn("Authorization", calls[0])

    def test_consent_and_source_no_mutation(self):
        def fetch(url, headers):
            if "api.github.com" in url:
                self.assertIn("Authorization", headers)
                return 200, None, json.dumps({"number": 7, "state": "closed", "comments": 1,
                                               "body": "untrusted @someone"}).encode()
            self.assertNotIn("Authorization", headers)
            return 200, None, b"public evidence"
        entries = [{"url": "https://example.com", "verified_on": "2026-01-01"}]
        candidates = [{"reason": "Consent requested: https://github.com/o/r/issues/7.",
                       "status": "rejected"}]
        original = copy.deepcopy((entries, candidates))
        report = build_report(entries, candidates, {"kind": "billing"}, Monitor({}, "token", fetch),
                              date(2026, 12, 16), "monthly", "o/r")
        self.assertEqual(report["consent_issue_activity"]["7"]["decision"], "manual-review-only")
        self.assertNotIn("body", report["consent_issue_activity"]["7"]["metadata"])
        self.assertEqual((entries, candidates), original)
        self.assertEqual(len(report["stale_evidence"]), 1)

    def test_adapters(self):
        self.assertEqual(adapter("https://www.npmjs.com/package/@scope/name"),
                         ("npm", "https://registry.npmjs.org/%40scope%2Fname/latest"))
        self.assertEqual(adapter("https://addons.mozilla.org/en-US/firefox/addon/example/")[0], "amo")
        self.assertIsNone(adapter("https://addons.mozilla.org@evil.com/en-US/firefox/addon/example/"))
        self.assertIsNone(adapter("https://raw.githubusercontent.com/a/b/main/../hacs.json"))
        self.assertEqual(parse_metadata("pypi", {"info": {"version": "1.2.3"}})["version"], "1.2.3")
        self.assertEqual(parse_metadata("hacs", {"homeassistant": "2026.1"})["minimum_homeassistant"], "2026.1")
        with self.assertRaises(ValueError):
            parse_metadata("amo", {"current_version": {"version": None}})

    def test_review_deduplication(self):
        report = {"sources": {"https://example.com": {"state": "changed-review", "digest": "abc"}},
                  "consent_issue_activity": {"7": {"metadata": {"state": "closed", "comments": 0}}}}
        rows = review_records([], report)
        self.assertEqual(len(rows), 2)
        self.assertEqual(merge_ledger(rows, rows), rows)
        self.assertTrue(all(row["decision"] == "requires-human-review" for row in rows.values()))

    def test_registry_change_pending(self):
        replies = iter([(200, None, b'{"version":"1.0"}'), (200, None, b'{"version":"2.0"}'),
                        (200, None, b'{"version":"2.0"}')])
        mon = Monitor({}, fetch=lambda *args: next(replies))
        url = "https://registry.npmjs.org/example/latest"
        self.assertEqual(mon.get(url, adapter_kind="npm")[0]["state"], "baseline")
        self.assertEqual(mon.get(url, adapter_kind="npm")[0]["state"], "changed-review")
        self.assertEqual(mon.get(url, adapter_kind="npm")[0]["state"], "changed-review")

    def test_stable_id_required_for_stars(self):
        entry = {"url": "https://github.com/a/b", "status": "documented",
                 "metadata": {"stars_at_admission": 12, "stars_observed": 99,
                              "license": "MIT", "repository_id": "42"}}
        info = {"id": 42, "full_name": "a/b", "stargazers_count": 100, "license": "MIT",
                "archived": False, "disabled": False}
        report = {"repositories": {"a/b": {"metadata": info}}}
        with patch("maintenance_publish.validate"):
            updated = apply_stars([entry], {"kind": "underrated"}, report)
            self.assertEqual(updated[0]["status"], "graduated")
            self.assertEqual(updated[0]["metadata"]["stars_at_admission"], 12)
            self.assertEqual(entry["metadata"]["stars_observed"], 99)
            self.assertEqual(apply_stars([entry], {"kind": "underrated"},
                             {"repositories": {"a/b": {"metadata": dict(info, id=43)}}}), [entry])
            no_id = copy.deepcopy(entry)
            del no_id["metadata"]["repository_id"]
            self.assertEqual(apply_stars([no_id], {"kind": "underrated"}, report), [no_id])

    def test_managed_pr_identity(self):
        row = {"headRefName": BRANCH, "state": "OPEN", "isCrossRepository": False,
               "headRepositoryOwner": {"login": "smresponsibilities"},
               "author": {"login": "github-actions[bot]"}}
        self.assertEqual(classify_prs([row], "smresponsibilities", True), "open")
        self.assertEqual(classify_prs([], "smresponsibilities", False), "new")
        self.assertEqual(classify_prs([dict(row, state="CLOSED")], "smresponsibilities", True),
                         "closed-unmerged")
        for rows in ([row, row], [dict(row, author={"login": "other"})],
                     [dict(row, isCrossRepository=True)]):
            with self.assertRaises(ValueError):
                classify_prs(rows, "smresponsibilities", True)

    def test_rate_limit_blocks_remaining_api_calls(self):
        calls = []
        def fetch(url, headers):
            calls.append(url)
            return 429, None, None
        mon = Monitor({}, "token", fetch)
        self.assertEqual(mon.api("/repos/a/b")[0]["state"], "unavailable")
        self.assertEqual(mon.api("/repos/c/d")[0]["state"], "unavailable")
        self.assertEqual(len(calls), 1)

    def test_rotation(self):
        items = [str(i) for i in range(101)]
        self.assertEqual(len(rotate(items, 40, date(2026, 12, 16))), 40)
        self.assertNotEqual(rotate(items, 40, date(2026, 12, 16)),
                            rotate(items, 40, date(2026, 12, 17)))


if __name__ == "__main__":
    unittest.main()
