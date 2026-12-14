"""Mock API and failure tests; never contact GitHub or write real comments."""
import copy
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import contributor_feedback as f

BASE, HEAD = "a"*40, "b"*40
REPO = "example/catalog"


class FakeAPI:
    def __init__(self):
        self.pr = {"number": 7, "state": "open", "base": {
            "repo": {"full_name": REPO}, "ref": "main", "sha": BASE},
            "head": {"sha": HEAD}}
        self.comments = []
        self.calls = []
        self.failure = None
        self.stale_on_second = False
        self.reads = 0

    def request(self, method, path, body=None):
        self.calls.append((method, path, body))
        if self.failure == (method, path):
            raise f.Unavailable("Mock API failure")
        if method == "GET" and "/pulls/" in path:
            self.reads += 1
            if self.stale_on_second and self.reads >= 2:
                self.pr["head"]["sha"] = "c"*40
            return copy.deepcopy(self.pr)
        if method == "GET":
            page = int(path.split("page=")[-1])
            return copy.deepcopy(self.comments[(page-1)*100:page*100])
        if method == "POST":
            self.comments.append({"id": 10000, "user": {"login": f.BOT, "type": "Bot"}, "body": body["body"]})
        if method == "PATCH":
            next(c for c in self.comments if c["id"] == int(path.rsplit("/",1)[1]))["body"] = body["body"]
        return {}

    def writes(self):
        return [c for c in self.calls if c[0] != "GET"]


class FeedbackTests(unittest.TestCase):
    def run_review(self, api, status="catalog-validated", code="", **kw):
        return f.reconcile(api, kw.get("repo", REPO), kw.get("number", 7),
                           kw.get("base", BASE), kw.get("head", HEAD), status, code)

    def test_create_update_idempotent_and_recovery(self):
        api = FakeAPI()
        self.assertEqual(self.run_review(api), "created")
        self.assertEqual(self.run_review(api), "unchanged")
        self.assertEqual(self.run_review(api, "rejected", "TRUST009"), "updated")
        self.assertIn("scripts/generate.py", api.comments[0]["body"])
        self.assertEqual(self.run_review(api, "rejected", "TRUST009"), "unchanged")
        self.assertEqual(self.run_review(api), "updated")
        self.assertEqual(len(api.comments), 1)
        self.assertEqual([x[0] for x in api.writes()], ["POST","PATCH","PATCH"])

    def test_forged_marker_and_pagination(self):
        api = FakeAPI()
        api.comments = [{"id": i, "user": {"login": "human", "type": "User"},
                         "body": f.MARKER + "\nforged"} for i in range(1,102)]
        api.comments.append({"id": 999, "user": {"login": f.BOT, "type": "Bot"}, "body": f.MARKER+"\nold"})
        self.assertEqual(self.run_review(api), "updated")
        self.assertTrue(api.writes()[0][1].endswith("/999"))
        self.assertEqual(api.comments[0]["body"], f.MARKER+"\nforged")

    def test_stale_closed_wrong_base_and_race(self):
        for mutate in (
            lambda a: a.pr.update(state="closed"),
            lambda a: a.pr["base"].update(ref="other"),
            lambda a: a.pr["head"].update(sha="c"*40),
            lambda a: a.pr["base"]["repo"].update(full_name="other/catalog"),
            lambda a: setattr(a,"stale_on_second",True),
        ):
            api = FakeAPI()
            mutate(api)
            self.assertEqual(self.run_review(api), "stale")
            self.assertFalse(api.writes())

    def test_bad_identity_duplicate_owned_and_pagination_limit(self):
        for kw in ({"number":True},{"number":-1},{"repo":"../unsafe"},{"head":"--help"}):
            api = FakeAPI()
            with self.assertRaises(f.Unavailable):
                self.run_review(api,**kw)
            self.assertFalse(api.calls)
        api = FakeAPI()
        api.comments = [{"id": i, "user": {"login": f.BOT, "type": "Bot"},
                         "body": f.MARKER+"\nold"} for i in (1,2)]
        with self.assertRaises(f.Unavailable):
            self.run_review(api)
        self.assertFalse(api.writes())
        api = FakeAPI()
        api.comments = [{"id": i, "user": {"login": "human"}, "body":"ordinary"} for i in range(2000)]
        with self.assertRaises(f.Unavailable):
            self.run_review(api)
        self.assertFalse(api.writes())

    def test_read_write_failure_no_retry(self):
        for method,path in (("GET","/repos/example/catalog/pulls/7"),
                            ("GET","/repos/example/catalog/issues/7/comments?per_page=100&page=1"),
                            ("POST","/repos/example/catalog/issues/7/comments")):
            api = FakeAPI()
            api.failure = (method,path)
            with self.assertRaises(f.Unavailable):
                self.run_review(api)
            self.assertEqual(sum(c[:2]==(method,path) for c in api.calls),1)
            self.assertFalse(api.comments)

    def test_fixed_diagnostics_and_no_raw_input_echo(self):
        raw="@attacker <script> https://example.org"
        for code in f.MESSAGES:
            msg=f.message("rejected",code,HEAD)
            self.assertIn(code,msg)
            self.assertIn("not admission or merge approval",msg)
        self.assertNotIn(raw,f.message("rejected",raw,HEAD))
        self.assertNotIn(raw,f.message(raw,raw,HEAD))

    def test_http_error_classification_and_redirect_policy(self):
        api=f.API("fixture-token")
        for code in (301,401,403,404,429,500,503):
            error=urllib.error.HTTPError("https://api.github.com/repos/example/catalog",code,
                                         "UNTRUSTED",{},io.BytesIO(b"UNTRUSTED"))
            with patch.object(api.opener,"open",side_effect=error) as call:
                with self.assertRaises(f.Unavailable) as exc:
                    api.request("GET","/repos/example/catalog")
                self.assertNotIn("UNTRUSTED",str(exc.exception))
                self.assertEqual("rate limited" in str(exc.exception),code in (403,429))
                call.assert_called_once()
        self.assertIsNone(f.NoRedirect().redirect_request(None,None,302,"",{}, "https://example.org"))
        print("FEEDBACK_MOCK: idempotence, forged marker, pagination, stale identity, rate limits, recovery and no redirect verified")


if __name__ == "__main__":
    unittest.main()
