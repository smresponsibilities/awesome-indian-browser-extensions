"""Dependency-free strict catalog validation, shared across bootstrap directories."""
import json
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

def canonical(url, evidence=False):
    if not isinstance(url, str) or any(ord(c) < 33 or ord(c) == 127 for c in url) or "\\" in url:
        raise ValueError("Invalid URL")
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password or p.port not in (None,443):
        raise ValueError("Expected HTTPS URL without credentials or custom port")
    if not evidence and (p.query or p.fragment):
        raise ValueError("Canonical URL must not have query or fragment")
    host = p.hostname.lower()
    path = p.path.rstrip("/")
    return host + (path.lower() if host == "github.com" else path)

def validate(entries, config):
    if not isinstance(entries, list):
        raise ValueError("Expected array")
    seen, ids = set(), set()
    fields = {"id","name","category","url","description","sources","verified_on","status","metadata"}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != fields:
            raise ValueError("Incorrect entry fields")
        for k in fields - {"sources","metadata"}:
            if not isinstance(entry[k], str) or not entry[k].strip() or any(ord(c) < 32 for c in entry[k]):
                raise ValueError("Missing or invalid " + k)
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", entry["id"]):
            raise ValueError("Invalid ID")
        url = canonical(entry["url"])
        if url in seen or entry["id"] in ids:
            raise ValueError("Duplicate canonical URL or ID")
        seen.add(url); ids.add(entry["id"])
        if entry["category"] not in config["categories"] or entry["status"] != "documented":
            raise ValueError("Unapproved category or status")
        if not isinstance(entry["sources"], list) or not entry["sources"]:
            raise ValueError("Evidence required")
        for source in entry["sources"]:
            canonical(source, evidence=True)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["verified_on"]) or date.fromisoformat(entry["verified_on"]) > datetime.now(timezone.utc).date():
            raise ValueError("Invalid verification date")
        metadata = entry["metadata"]
        if not isinstance(metadata, dict) or set(metadata) != set(config["metadata_fields"]):
            raise ValueError("Missing or unexpected product metadata")
        if any(not isinstance(v,str) or not v.strip() or any(ord(c)<32 for c in v) for v in metadata.values()):
            raise ValueError("Metadata must contain explicit text or unknown")
        if config["kind"] == "resumes" and metadata["consent"] != "explicit-opt-in":
            raise ValueError("Explicit opt-in required")
    return len(entries)

if __name__ == "__main__":
    entries = load("entries.json")
    print("Validated", validate(entries, load("config.json")), "documented entries")
    if not entries:
        print("Infrastructure only; no qualified catalog or launch claim.")
