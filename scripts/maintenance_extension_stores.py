"""Read only vendor extension update manifests; never follow package links."""
import re
from urllib.parse import urlencode, urlsplit, parse_qs
from xml.etree import ElementTree

ID = re.compile(r"[a-p]{32}")
VERSION = re.compile(r"[0-9]{1,5}(?:\.[0-9]{1,5}){0,3}")
NS = "{http://www.google.com/update2/response}"
# Fixed client compatibility baseline, not a claim of latest browser release.
CLIENT_VERSION = "141.0.0.0"
ENDPOINTS = {
    "chrome-store": "https://clients2.google.com/service/update2/crx",
    "edge-store": "https://edge.microsoft.com/extensionwebstorebase/v1/crx",
}


def store_endpoint(kind, extension_id):
    if kind not in ENDPOINTS or not ID.fullmatch(extension_id):
        raise ValueError("Invalid store identity")
    return ENDPOINTS[kind] + "?" + urlencode({
        "response": "updatecheck", "acceptformat": "crx3",
        "prodversion": CLIENT_VERSION, "x": "id=" + extension_id + "&v=0.0.0.0&uc",
    })


def store_adapter(url):
    try:
        p = urlsplit(url)
        if p.scheme != "https" or p.netloc != p.hostname or p.query or p.fragment:
            return None
        path = p.path.rstrip("/")
        if p.hostname == "chromewebstore.google.com":
            match = re.fullmatch(r"/detail/(?:[A-Za-z0-9_-]+/)?([a-p]{32})", path)
            kind = "chrome-store"
        elif p.hostname == "chrome.google.com":
            match = re.fullmatch(r"/webstore/detail/(?:[A-Za-z0-9_-]+/)?([a-p]{32})", path)
            kind = "chrome-store"
        elif p.hostname == "microsoftedge.microsoft.com":
            match = re.fullmatch(r"/addons/detail/(?:[A-Za-z0-9_-]+/)?([a-p]{32})", path)
            kind = "edge-store"
        else:
            return None
        return (kind, store_endpoint(kind, match[1])) if match else None
    except (ValueError, TypeError):
        return None


def parse_store(kind, url, body):
    # Restrict encoding and reject all declarations other than XML header.
    # No external entity processing, no binary package parsing.
    if len(body) > 65536:
        raise ValueError("Oversized store response")
    try:
        raw = body.decode("utf-8", errors="strict")
        if "<!" in raw or "\x00" in raw:
            raise ValueError("Unsafe XML declaration")
        p = urlsplit(url)
        query = parse_qs(p.query, strict_parsing=True)
        inner = query["x"][0]
        match = re.fullmatch(r"id=([a-p]{32})&v=0\.0\.0\.0&uc", inner)
        if not match or url != store_endpoint(kind, match[1]):
            raise ValueError("Unexpected endpoint")
        ident = match[1]
        root = ElementTree.fromstring(raw)
        if root.tag != NS + "gupdate":
            raise ValueError("Unexpected XML root")
        apps = [a for a in root.findall(NS + "app") if a.get("appid") == ident]
        if len(apps) != 1 or apps[0].get("status", "ok") != "ok":
            raise ValueError("No verified extension match")
        checks = apps[0].findall(NS + "updatecheck")
        if len(checks) != 1 or checks[0].get("status", "ok") != "ok":
            raise ValueError("No offered version")
        version = checks[0].get("version", "")
        if not VERSION.fullmatch(version) or any(int(x) > 65535 for x in version.split(".")):
            raise ValueError("Invalid version")
        return {"extension_id": ident, "version": version, "client_version": CLIENT_VERSION,
                "scope": "offered-update-not-universal-latest"}
    except (ElementTree.ParseError, UnicodeError, KeyError, IndexError) as exc:
        raise ValueError("Invalid store update response") from exc
