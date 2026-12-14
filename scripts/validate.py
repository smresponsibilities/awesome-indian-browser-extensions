"""Dependency-free strict catalog validation, shared across bootstrap directories."""
import json
import ipaddress
import unicodedata
import re
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
def unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("Duplicate JSON key: " + k)
        result[k] = v
    return result

def reject(value):
    raise ValueError("Nonstandard JSON constant: " + value)

def load(name):
    return json.loads((ROOT / "data" / name).read_text(encoding="utf-8"),
                      object_pairs_hook=unique, parse_constant=reject)

def safe_url(url, canonical_only=False):
    if not isinstance(url, str) or not url or any(
        c.isspace() or unicodedata.category(c).startswith('C') or c in '\\<>()'
        for c in url
    ):
        raise ValueError('Invalid URL characters')
    p = urlsplit(url)
    if p.scheme != 'https' or not p.hostname or p.username is not None or p.password is not None or p.port not in (None, 443):
        raise ValueError('Expected credential-free HTTPS URL on port 443')
    if canonical_only and ('?' in url or '#' in url):
        raise ValueError('Canonical URL must not contain query or fragment')
    host = p.hostname.rstrip('.').encode('idna').decode('ascii').lower()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if '.' not in host or not re.fullmatch(r'[a-z0-9.-]+', host) or any(
            not label or label.startswith('-') or label.endswith('-') or len(label) > 63
            for label in host.split('.')
        ) or host.endswith(('.local', '.localhost', '.internal', '.test', '.invalid')):
            raise ValueError('Expected public hostname')
        if not re.search(r'[a-z]', host.rsplit('.', 1)[-1]):
            raise ValueError('Ambiguous numeric hostname')
    else:
        if not address.is_global or address.is_multicast:
            raise ValueError('Non-public IP literal')
    return p, host

def canonical(url):
    p, host = safe_url(url, canonical_only=True)
    path = p.path.rstrip('/')
    if re.search(r'%(?![0-9a-fA-F]{2})', path):
        raise ValueError('Malformed URL encoding')
    def normalize(match):
        ch = chr(int(match.group()[1:], 16))
        return ch if re.fullmatch(r'[A-Za-z0-9._~-]', ch) else match.group().upper()
    path = re.sub(r'%[0-9a-fA-F]{2}', normalize, path)
    if any(x in ('.', '..') for x in path.split('/')):
        raise ValueError('Ambiguous dot segment')
    if host == 'github.com':
        path = path.lower()
        if len(path.strip('/').split('/')) == 2 and path.endswith('.git'):
            path = path[:-4]
    return host + path

def identity(name):
    return ' '.join(unicodedata.normalize('NFKC', name).casefold().split())

def valid_text(value):
    return isinstance(value, str) and bool(value.strip()) and not any(
        unicodedata.category(c).startswith('C') for c in value
    )

def validate(entries, config):
    if not isinstance(entries, list):
        raise ValueError("Expected array")
    seen, ids, names = set(), set(), set()
    fields = {"id","name","category","url","description","sources","verified_on","status","metadata"}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != fields:
            raise ValueError("Incorrect entry fields")
        for k in fields - {"sources","metadata"}:
            if not valid_text(entry[k]):
                raise ValueError("Missing or invalid " + k)
        if any(re.search(r'@|#\d|https?://|www\.', entry[k], re.IGNORECASE)
               for k in ("name", "description")):
            raise ValueError("Unreviewed link or notification-like entry text")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", entry["id"]):
            raise ValueError("Invalid ID")
        url = canonical(entry["url"])
        name = identity(entry["name"])
        if url in seen or entry["id"] in ids or name in names:
            raise ValueError("Duplicate canonical URL or ID")
        seen.add(url); ids.add(entry["id"]); names.add(name)
        if entry["category"] not in config["categories"] or entry["status"] != "documented":
            raise ValueError("Unapproved category or status")
        if not isinstance(entry["sources"], list) or not entry["sources"]:
            raise ValueError("Evidence required")
        for source in entry["sources"]:
            safe_url(source)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["verified_on"]) or date.fromisoformat(entry["verified_on"]) > datetime.now(timezone.utc).date():
            raise ValueError("Invalid verification date")
        metadata = entry["metadata"]
        if not isinstance(metadata, dict) or set(metadata) != set(config["metadata_fields"]):
            raise ValueError("Missing or unexpected product metadata")
        if any(not valid_text(v) for v in metadata.values()):
            raise ValueError("Metadata must contain explicit text or unknown")
        if config["kind"] == "resumes" and metadata["consent"] != "explicit-opt-in":
            raise ValueError("Explicit opt-in required")
    return len(entries)

if __name__ == "__main__":
    entries = load("entries.json")
    print("Validated", validate(entries, load("config.json")), "documented entries")
    if not entries:
        print("Infrastructure only; no qualified catalog or launch claim.")
