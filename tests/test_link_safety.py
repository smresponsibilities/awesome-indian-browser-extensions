import unittest
from unittest.mock import patch
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_links import public_endpoint, check

def addr(ip):
    return (2, 1, 6, "", (ip, 443))

class LinkSafetyTests(unittest.TestCase):
    def test_reject_unsafe_scheme_and_credentials(self):
        for url in ("http://example.com", "https://user@example.com", "https://example.com:8443", "https://example.com/\n"):
            self.assertEqual(check(url)["review"], "blocked-unsafe-url")
    def test_private_and_mixed_dns(self):
        for ips in (["127.0.0.1"], ["169.254.169.254"], ["10.0.0.1"], ["8.8.8.8", "192.168.1.1"], ["::1"], ["ff02::1"]):
            with patch("socket.getaddrinfo", return_value=[addr(ip) for ip in ips]):
                self.assertEqual(check("https://example.com")["review"], "blocked-unsafe-url")
    def test_public_dns(self):
        with patch("socket.getaddrinfo", return_value=[addr("8.8.8.8")]):
            self.assertEqual(public_endpoint("https://example.com")[2], ["8.8.8.8"])
    def test_redirect_not_followed(self):
        with patch("socket.getaddrinfo", return_value=[addr("8.8.8.8")]), patch("check_links.PinnedHTTPS") as cls:
            cls.return_value.getresponse.return_value.status = 302
            self.assertEqual(check("https://example.com")["review"], "redirect-manual-review")
            cls.return_value.request.assert_called_once()
