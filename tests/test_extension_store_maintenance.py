import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from maintenance_extension_stores import store_endpoint, parse_store
from maintenance_adapters import adapter
from autonomous_maintenance import Monitor

ID = "a" * 32
URL = store_endpoint("chrome-store", ID)


def xml(ident=ID, version="1.2.3", status="ok"):
    return (f'<gupdate xmlns="http://www.google.com/update2/response" protocol="2.0">'
            f'<app appid="{ident}"><updatecheck status="{status}" version="{version}" '
            'codebase="https://untrusted.example/never-fetch.crx"/></app></gupdate>').encode()


class StoreTests(unittest.TestCase):
    def test_listing_identity(self):
        self.assertEqual(adapter("https://chromewebstore.google.com/detail/example/" + ID),
                         ("chrome-store", URL))
        self.assertEqual(adapter("https://microsoftedge.microsoft.com/addons/detail/example/" + ID)[0],
                         "edge-store")
        for u in ("https://chromewebstore.google.com@evil.example/detail/" + ID,
                  "https://chromewebstore.google.com/detail/" + ID + "?token=x",
                  "https://chromewebstore.google.com/detail/" + "z" * 32):
            self.assertIsNone(adapter(u))

    def test_xml_validation(self):
        self.assertEqual(parse_store("chrome-store", URL, xml())["version"], "1.2.3")
        for b in (xml("b"*32), xml(version="not-a-version"), xml(status="noupdate"),
                  b'<!DOCTYPE x [<!ENTITY x SYSTEM "file:///etc/passwd">]><x>&x;</x>',
                  b'Cr24binary', b"x"*65537):
            with self.assertRaises(ValueError):
                parse_store("chrome-store", URL, b)

    def test_no_package_follow_or_auth(self):
        calls = []
        responses = iter([(200, '"1"', xml()), (200, '"2"', xml(version="2.0")), (304, None, None)])
        def fetch(url, headers):
            calls.append((url, headers))
            return next(responses)
        m = Monitor({}, "token", fetch)
        self.assertEqual(m.get(URL, adapter_kind="chrome-store")[0]["state"], "baseline")
        self.assertEqual(m.get(URL, adapter_kind="chrome-store")[0]["state"], "changed-review")
        self.assertEqual(m.get(URL, adapter_kind="chrome-store")[1]["version"], "2.0")
        self.assertTrue(all(u == URL and "Authorization" not in h for u,h in calls))
