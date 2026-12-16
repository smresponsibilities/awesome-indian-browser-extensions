import hashlib
import json
import socket
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from autonomous_maintenance import Monitor, repo_key, request, rotate, build_report
from check_links import public_endpoint
from maintenance_candidates import inspect_candidates

TODAY = date(2026, 12, 16)


class MaintenanceEdgeCases(unittest.TestCase):
    def test_token_cannot_go_to_http_or_other_origin(self):
        fetch = MagicMock()
        mon = Monitor({}, "secret", fetch)
        for url in ("http://api.github.com/repos/a/b", "https://api.github.com.evil.com/repos/a/b",
                    "https://api.github.com@evil.com/repos/a/b", "https://api.github.com:443/repos/a/b"):
            self.assertEqual(mon.get(url, api=True)[0]["state"], "unavailable")
        fetch.assert_not_called()

    def test_bad_cache_and_unsolicited_304(self):
        url = "https://example.com/"
        key = hashlib.sha256(("public|" + url).encode()).hexdigest()
        for row in ({"digest": "x", "etag": "old", "pending": False},
                    {"digest": "0"*64, "etag": "bad\nheader", "pending": False}):
            mon = Monitor({key: row}, fetch=MagicMock(return_value=(304, None, None)))
            self.assertEqual(mon.get(url)[0]["state"], "unavailable")
            self.assertNotIn("If-None-Match", mon.fetch.call_args.args[1])

    def test_private_malformed_or_incomplete_search(self):
        path = "/search/repositories?q=india"
        for body in ({"items": [], "incomplete_results": True}, {"items": None}, []):
            mon = Monitor({}, "t", lambda *a: (200, None, json.dumps(body).encode()))
            self.assertEqual(mon.api(path)[0]["state"], "unavailable")
        raw = {"items": [None, {"full_name":"a/b","id":1,"stargazers_count":2,"private":True},
                         {"full_name":"a/c","id":True,"stargazers_count":2},
                         {"full_name":"a/d","id":3,"stargazers_count":2,"private":False}]}
        mon = Monitor({}, "t", lambda *a: (200, None, json.dumps(raw).encode()))
        self.assertEqual(mon.api(path)[1], [{"full_name":"a/d","id":3,"stars":2}])

    def test_bad_cached_repository_never_becomes_star_evidence(self):
        path = "/repos/a/b"
        key = hashlib.sha256(("api|https://api.github.com" + path).encode()).hexdigest()
        cache = {key: {"digest":"0"*64, "etag":"old", "pending":False, "value":{"id":42}}}
        mon = Monitor(cache, "t", MagicMock(return_value=(304, None, None)))
        self.assertIsNone(mon.api(path)[1])
        self.assertNotIn("If-None-Match", mon.fetch.call_args.args[1])

    def test_release_asset_download_count_is_not_change(self):
        data = {"tag_name":"v1","published_at":"2026-01-01T00:00:00Z","assets":[{"download_count":1}]}
        mon = Monitor({}, "t", lambda *a: (200, None, json.dumps(data).encode()))
        path = "/repos/a/b/releases/latest"
        self.assertEqual(mon.api(path)[0]["state"], "baseline")
        data["assets"][0]["download_count"] = 99
        self.assertEqual(mon.api(path)[0]["state"], "unchanged")
        data["tag_name"] = "v2"
        self.assertEqual(mon.api(path)[0]["state"], "changed-review")

    def test_mixed_dns_and_redirect_never_followed(self):
        public = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))
        private = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        with patch("check_links.socket.getaddrinfo", return_value=[public, private]):
            with self.assertRaisesRegex(ValueError, "Non-public"):
                public_endpoint("https://example.com/")
        response = MagicMock(status=302)
        response.getheader.return_value = None
        with patch("autonomous_maintenance.public_endpoint", return_value=(__import__("urllib.parse", fromlist=["urlsplit"]).urlsplit("https://example.com"), "example.com", ["8.8.8.8"])), patch("autonomous_maintenance.PinnedHTTPS") as connection:
            connection.return_value.getresponse.return_value = response
            self.assertEqual(request("https://example.com", {})[0], 302)
            connection.assert_called_once()
            response.read.assert_not_called()

    def test_body_cap_and_long_retry(self):
        from urllib.parse import urlsplit
        for status, retry, body, expected in ((200,None,b"12345",(200,None,None)),(429,"60",b"", (429,None,None))):
            response = MagicMock(status=status)
            response.getheader.side_effect = lambda name: retry if name == "Retry-After" else None
            response.read.return_value = body
            with patch("autonomous_maintenance.public_endpoint", return_value=(urlsplit("https://example.com"), "example.com", ["8.8.8.8"])), patch("autonomous_maintenance.PinnedHTTPS") as conn, patch("autonomous_maintenance.time.sleep") as sleep:
                conn.return_value.getresponse.return_value = response
                self.assertEqual(request("https://example.com", {}, limit=4), expected)
                conn.assert_called_once()
                sleep.assert_not_called()

    def test_rotation_complete_and_bounded(self):
        for n in (1,39,40,41,79,101,137):
            items = [str(i) for i in range(n)]
            seen = set()
            from datetime import timedelta
            for day in range((n+39)//40):
                page = rotate(items,40,TODAY+timedelta(days=day))
                self.assertLessEqual(len(page),40)
                seen.update(page)
            self.assertEqual(seen,set(items))

    def test_rejected_alias_and_resume_report_privacy(self):
        mon = MagicMock()
        mon.api.return_value = ({"state":"unavailable"}, None)
        mon.get.return_value = ({"state":"unavailable"}, None)
        candidates = [{"url":"https://github.com/a/b","status":"rejected"},
                      {"url":"https://github.com/A/B.git","status":"pending"}]
        report = build_report([], candidates, {"kind":"underrated"}, mon, TODAY,"weekly","")
        self.assertEqual(report["candidate_monitoring"]["source_total"],0)
        mon.get.assert_not_called()
        c = [{"url":"https://example.com/resume.pdf","status":"pending"}]
        report = build_report([],c,{"kind":"resumes"},mon,TODAY,"monthly","")
        self.assertNotIn("resume.pdf", json.dumps(report))

    def test_canonical_repo_query_and_dot_rejection(self):
        for url in ("https://github.com/a/b?token=x","https://github.com/a/b#x","https://github.com/a/..git","https://github.com/a/...git"):
            self.assertIsNone(repo_key(url))

    def test_pagination_hard_cap(self):
        monitor = MagicMock()
        rows = [{"full_name":f"a/r{i}","id":i+1,"stars":1} for i in range(100)]
        monitor.api.return_value = ({"state":"baseline"}, rows)
        result = inspect_candidates([],[],{"kind":"underrated"},monitor,TODAY,"weekly",repo_key,rotate,lambda u:None)
        self.assertEqual(len(result["discovery"]),30)
        self.assertEqual(monitor.api.call_count,2)
