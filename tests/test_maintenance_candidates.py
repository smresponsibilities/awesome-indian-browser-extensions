import copy
import sys
import unittest
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from autonomous_maintenance import build_report
from maintenance_candidates import SEARCH, candidate_url
from maintenance_publish import review_records, merge_ledger

TODAY = date(2026, 12, 16)


class FakeMonitor:
    def __init__(self):
        self.api_calls = []
        self.public_calls = []

    def api(self, path):
        self.api_calls.append(path)
        if path.startswith("/search/"):
            rows = [{"full_name": "Owner/Rejected", "id": 10, "stars": 1},
                    {"full_name": "new/repo", "id": 20, "stars": 3},
                    {"full_name": "alias/repo", "id": 20, "stars": 3},
                    {"full_name": "new/popular", "id": 21, "stars": 100}]
            return {"state": "baseline", "http": 200}, rows
        if path.endswith("/releases/latest"):
            return {"state": "changed-review"}, {"tag_name": "v2"}
        return {"state": "baseline"}, {"id": 1, "archived": False, "disabled": False}

    def get(self, url, adapter_kind=None):
        self.public_calls.append(url)
        return {"state": "changed-review", "digest": "fixture"}, None


class CandidateMaintenanceTests(unittest.TestCase):
    def test_active_queue_and_dedup(self):
        c = [{"url": "https://github.com/owner/rejected", "status": "rejected"},
             {"url": "https://github.com/owner/active", "status": "under-review", "checked_on": "2026-01-01"},
             {"url": "https://example.com/secret?token=fixture", "status": "pending"},
             {"url": "https://example.com/public", "status": "requires-manual-verification"}]
        snapshot = copy.deepcopy(c)
        monitor = FakeMonitor()
        report = build_report([], c, {"kind": "underrated"}, monitor, TODAY, "weekly", "o/r")
        queue = report["candidate_monitoring"]
        self.assertEqual(queue["active"], 3)
        self.assertEqual(queue["repository_total"], 1)
        self.assertEqual(queue["source_total"], 2)
        self.assertEqual([x["repository"] for x in report["discovery"]], ["new/repo"])
        self.assertNotIn("/repos/owner/rejected", monitor.api_calls)
        self.assertFalse(any("secret" in x for x in monitor.public_calls))
        self.assertEqual(c, snapshot)
        self.assertTrue(any(x["type"] == "candidate-source-review" for x in review_records([], report).values()))

    def test_resume_privacy(self):
        monitor = FakeMonitor()
        c = [{"url": "https://github.com/owner/resume", "status": "pending"},
             {"url": "https://example.com/resume.pdf", "status": "under-review"}]
        report = build_report([], c, {"kind": "resumes"}, monitor, TODAY, "monthly", "o/r")
        self.assertEqual(monitor.public_calls, [])
        self.assertFalse(any(x.startswith("/repos/owner/") for x in monitor.api_calls))
        self.assertEqual(report["candidate_monitoring"]["source_total"], 0)

    def test_all_kinds_and_daily(self):
        self.assertEqual(len(SEARCH), 10)
        for kind in SEARCH:
            monitor = FakeMonitor()
            build_report([], [], {"kind": kind}, monitor, TODAY, "weekly", "o/r")
            self.assertTrue(any(x.startswith("/search/") for x in monitor.api_calls))
            monitor = FakeMonitor()
            build_report([], [], {"kind": kind}, monitor, TODAY, "daily", "o/r")
            self.assertFalse(any(x.startswith("/search/") for x in monitor.api_calls))

    def test_unsafe_candidate_url(self):
        for url in ("https://127.0.0.1/a", "https://example.com/a?token=x", "https://example.com/a#b",
                    "https://user@example.com/a", "http://example.com", None):
            self.assertIsNone(candidate_url(url))


    def test_persistent_leads_and_stale_evidence(self):
        c = [{"url": "https://example.com/public", "status": "pending", "checked_on": "2026-01-01"},
             {"url": "https://github.com/owner/rejected", "status": "rejected"}]
        report = build_report([], c, {"kind": "underrated"}, FakeMonitor(), TODAY, "weekly", "o/r")
        rows = review_records([], report)
        self.assertEqual(sum(x["type"] == "candidate-discovery-review" for x in rows.values()), 1)
        self.assertEqual(sum(x["type"] == "candidate-freshness-review" for x in rows.values()), 1)
        altered = copy.deepcopy(report)
        altered["candidate_monitoring"]["discovery"][0]["stars"] += 1
        altered["candidate_monitoring"]["stale"][0]["age_days"] += 1
        self.assertEqual(merge_ledger(rows, review_records([], altered)), rows)
        altered["candidate_monitoring"]["discovery"].append(
            {"repository": "owner/repo?token=x", "repository_id": 42, "decision": "unreviewed-search-result"})
        self.assertEqual(review_records([], altered), rows)

    def test_no_unadmitted_resume_url_in_ledger(self):
        c = [{"url": "https://example.com/resume.pdf", "status": "pending"}]
        report = build_report([], c, {"kind": "resumes"}, FakeMonitor(), TODAY, "monthly", "o/r")
        self.assertNotIn("resume.pdf", str(review_records([], report)))

    def test_catalog_stale_evidence_identity(self):
        entries = [{"url": "https://example.com/admitted"}]
        report = {"stale_evidence": [
            {"url": entries[0]["url"], "review": "refresh-required", "age_days": 91},
            {"url": "https://example.com/unknown", "review": "refresh-required", "age_days": 99}]}
        rows = review_records(entries, report)
        self.assertEqual(len(rows), 1)
        self.assertEqual(next(iter(rows.values()))["type"], "catalog-freshness-review")
