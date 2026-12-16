import copy
import json
import sys
import unittest
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from autonomous_maintenance import Monitor, objective, repo_key, rotate, build_report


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

    def test_rotation(self):
        items = [str(i) for i in range(101)]
        self.assertEqual(len(rotate(items, 40, date(2026, 12, 16))), 40)
        self.assertNotEqual(rotate(items, 40, date(2026, 12, 16)),
                            rotate(items, 40, date(2026, 12, 17)))


if __name__ == "__main__":
    unittest.main()
