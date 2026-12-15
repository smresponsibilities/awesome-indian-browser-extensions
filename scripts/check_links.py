"""Read-only HTTPS link audit; do not follow redirects automatically."""
import http.client
import ipaddress
import json
import socket
import ssl
import time
from urllib.parse import urlsplit
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def public_endpoint(url):
    if not isinstance(url, str) or any(ord(c) < 33 or ord(c) == 127 for c in url) or "\\" in url:
        raise ValueError("Invalid URL")
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password or p.port not in (None, 443):
        raise ValueError("Only public HTTPS on port 443 is permitted")
    host = p.hostname.encode("idna").decode("ascii")
    ips = sorted({r[4][0] for r in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)})
    if not ips or any(not ipaddress.ip_address(ip).is_global or ipaddress.ip_address(ip).is_multicast for ip in ips):
        raise ValueError("Non-public destination")
    return p, host, ips

class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, ip):
        super().__init__(host, 443, timeout=8, context=ssl.create_default_context())
        self.ip = ip
    def connect(self):
        raw = socket.create_connection((self.ip, 443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise

def check(url):
    conn = None
    try:
        p, host, ips = public_endpoint(url)
        conn = PinnedHTTPS(host, ips[0])
        path = p.path or "/"
        if p.query:
            path += "?" + p.query
        conn.request("HEAD", path, headers={"User-Agent": "DirectoryLinkReview/2.0"})
        result = conn.getresponse()
        status = result.status
        review = ("redirect-manual-review" if 300 <= status < 400 else
                  "reachable" if 200 <= status < 300 else
                  "possible-broken" if status in (404, 410) else "manual-review")
        return {"url": url, "status": status, "review": review}
    except (ValueError, UnicodeError):
        return {"url": url, "status": None, "review": "blocked-unsafe-url"}
    except (OSError, http.client.HTTPException):
        return {"url": url, "status": None, "review": "temporary-or-network"}
    finally:
        if conn:
            conn.close()

if __name__ == "__main__":
    entries = json.loads((ROOT / "data/entries.json").read_text(encoding="utf-8"))
    urls = sorted({e[k] for e in entries for k in ("url", "primary_source", "affiliation_source") if e.get(k)} |
                  {u for e in entries for u in e.get("sources", [])})
    # Bound network work. Never change entries or classify a timeout as a removal.
    for url in urls[:100]:
        print(json.dumps(check(url)), flush=True)
        time.sleep(1)
    if len(urls) > 100:
        print(json.dumps({"review": "remaining-manual", "count": len(urls)-100}))
