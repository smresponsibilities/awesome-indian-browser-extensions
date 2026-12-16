"""Read-only directory maintenance. No admission, outreach or catalog writes."""
import argparse
import hashlib
import http.client
import json
import os
import re
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo
from datetime import datetime

from check_links import public_endpoint, PinnedHTTPS
from validate import ROOT, load, validate
from review_freshness import review
from maintenance_adapters import adapter, parse_metadata
from maintenance_extension_stores import ENDPOINTS, parse_store, store_endpoint
from maintenance_candidates import inspect_candidates

REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+")
MAX_BODY = 1024 * 1024
MAX_REPOS = 40
MAX_SOURCES = 50


def repo_key(url):
    try:
        p = urlsplit(url)
    except (ValueError, TypeError):
        return None
    parts = p.path.strip("/").split("/")
    if p.scheme != "https" or p.netloc.lower() != "github.com" or len(parts) != 2:
        return None
    name = "/".join(parts).removesuffix(".git").lower()
    if not REPO.fullmatch(name) or parts[1] in (".", ".."):
        return None
    return name


def entries_urls(entry):
    return {u for u in [entry.get("url"), entry.get("primary_source"),
                        entry.get("affiliation_source"), *entry.get("sources", [])]
            if isinstance(u, str) and u.startswith("https://")}


def rotate(items, limit, today, cadence=1):
    items = sorted(set(items))
    if len(items) <= limit:
        return items
    start = ((today.toordinal() // cadence) * limit) % len(items)
    return (items[start:] + items[:start])[:limit]


def request(url, headers, limit=MAX_BODY, tries=2):
    """Use the existing DNS-pinning implementation; never follow redirects."""
    for attempt in range(tries):
        conn = None
        try:
            p, host, ips = public_endpoint(url)
            conn = PinnedHTTPS(host, ips[0])
            path = p.path or "/"
            if p.query:
                path += "?" + p.query
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            status = response.status
            etag = response.getheader("ETag")
            if etag and (len(etag) > 512 or not all(32 <= ord(c) < 127 for c in etag)):
                etag = None
            if status in (429, 500, 502, 503, 504) and attempt + 1 < tries:
                retry = response.getheader("Retry-After")
                # Never retry a long backoff or exhausted quota.
                if retry and (not retry.isdecimal() or int(retry) > 5):
                    return status, None, None
                time.sleep(int(retry) if retry else 1)
                continue
            if status != 200:
                return status, etag, None
            if headers.get("Accept") == "application/xml, text/xml":
                media = (response.getheader("Content-Type") or "").split(";")[0].strip().lower()
                if media not in ("application/xml", "text/xml"):
                    return status, etag, None
                limit = min(limit, 65536)
            body = response.read(limit + 1)
            return (status, etag, body) if len(body) <= limit else (status, etag, None)
        except (OSError, ValueError, UnicodeError, http.client.HTTPException):
            return None, None, None
        finally:
            if conn:
                conn.close()
    return None, None, None


class Monitor:
    def __init__(self, cache, token="", fetch=request):
        self.cache = cache
        self.token = token
        self.fetch = fetch
        self.api_blocked = False

    def get(self, url, api=False, adapter_kind=None):
        if api and (urlsplit(url).netloc != "api.github.com" or not self.token or self.api_blocked):
            return {"state": "unavailable"}, None
        key = hashlib.sha256((("api|" if api else "public|") + url + ("|" + adapter_kind if adapter_kind else "")).encode()).hexdigest()
        old = self.cache.get(key, {})
        headers = {"User-Agent": "DirectoryMaintenance/1.0", "Accept-Encoding": "identity"}
        if adapter_kind in ENDPOINTS:
            headers["Accept"] = "application/xml, text/xml"
        if api:
            headers.update({"Authorization": "Bearer " + self.token,
                            "Accept": "application/vnd.github+json",
                            "X-GitHub-Api-Version": "2022-11-28"})
        if isinstance(old.get("etag"), str) and len(old["etag"]) <= 512 and all(
                32 <= ord(c) < 127 for c in old["etag"]):
            headers["If-None-Match"] = old["etag"]
        status, etag, body = self.fetch(url, headers)
        if status == 304 and "digest" in old:
            return {"state": "changed-review" if old.get("pending") else "unchanged",
                    "http": 304, "digest": old["digest"]}, old.get("value")
        if api and status in (403, 429):
            self.api_blocked = True
        if status != 200 or body is None:
            state = ("redirect-review" if status in (301, 302, 303, 307, 308)
                     else "possible-missing" if status in (404, 410)
                     else "unavailable")
            return {"state": state, "http": status}, None
        digest = hashlib.sha256(body).hexdigest()
        state = "baseline" if not old.get("digest") else (
            "unchanged" if old["digest"] == digest else "changed-review")
        value = None
        if api:
            try:
                raw = json.loads(body)
                # Persist only selected public objective values, never issue text.
                if "/search/repositories?" in url:
                    value = [{"full_name": x["full_name"], "stars": x["stargazers_count"], "id": x["id"]}
                             for x in raw["items"][:30]]
                elif url.endswith("/releases/latest"):
                    value = {k: raw.get(k) for k in ("tag_name", "published_at")}
                elif "/issues/" in url:
                    value = {k: raw.get(k) for k in ("number", "state", "comments", "updated_at")}
                else:
                    value = {k: raw.get(k) for k in ("id", "full_name", "stargazers_count",
                              "archived", "disabled", "pushed_at")}
                    value["license"] = (raw.get("license") or {}).get("spdx_id")
            except (ValueError, TypeError, KeyError, AttributeError):
                return {"state": "unavailable", "http": status}, None
        if adapter_kind:
            try:
                value = (parse_store(adapter_kind, url, body) if adapter_kind in ENDPOINTS
                         else parse_metadata(adapter_kind, json.loads(body)))
                digest = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
                state = "baseline" if not old.get("digest") else (
                    "unchanged" if old["digest"] == digest else "changed-review")
            except (ValueError, TypeError, KeyError, AttributeError):
                return {"state": "unavailable", "http": status}, None
        pending = ((not api or url.endswith("/releases/latest")) and (state == "changed-review" or bool(old.get("pending"))))
        self.cache[key] = {"digest": digest, "etag": etag, "value": value, "pending": pending}
        return {"state": "changed-review" if pending else state, "http": status, "digest": digest}, value

    def api(self, path):
        return self.get("https://api.github.com" + path, api=True)


def objective(entry, key, info):
    """Propose changes only for an exact, available and active repository."""
    if not isinstance(info, dict) or str(info.get("full_name", "")).lower() != key:
        return None
    if info.get("archived") is not False or info.get("disabled") is not False:
        return None
    meta = entry.get("metadata", {})
    stars = info.get("stargazers_count")
    if type(stars) is not int or stars < 0 or info.get("license") != meta.get("license"):
        return None
    if type(meta.get("stars_at_admission")) is not int or "stars_observed" not in meta:
        return None
    if not 0 <= meta["stars_at_admission"] < 100:
        return None
    status = "graduated" if stars >= 100 or entry.get("status") == "graduated" else entry["status"]
    if stars == meta["stars_observed"] and status == entry["status"]:
        return None
    return {"url": entry["url"], "repository": key, "stars_at_admission": meta["stars_at_admission"],
            "previous_stars": meta["stars_observed"], "stars_observed": stars, "status": status}


def build_report(entries, candidates, config, monitor, today, mode, own_repo):
    urls = set()
    keys = set()
    for e in entries:
        urls.update(entries_urls(e))
        for u in (e.get("url"), e.get("primary_source")):
            if isinstance(u, str) and repo_key(u):
                keys.add(repo_key(u))
    observations, releases, proposals, consent, sources, discovery = {}, {}, [], {}, {}, []
    registries = {}
    for key in rotate(keys, MAX_REPOS, today):
        result, info = monitor.api("/repos/" + key)
        observations[key] = dict(result, metadata=info)
        if info:
            r, release = monitor.api("/repos/" + key + "/releases/latest")
            releases[key] = dict(r, metadata=release)
        if config.get("kind") == "underrated":
            for e in entries:
                roots = {repo_key(u) for u in (e.get("url"), e.get("primary_source")) if isinstance(u, str)} - {None}
                if roots == {key}:
                    proposal = objective(e, key, info)
                    if proposal:
                        proposals.append(proposal)
    # Only poll explicitly recorded issues inside this directory; never read
    # comment bodies or infer consent from issue status or comment counts.
    if REPO.fullmatch(own_repo):
        pattern = re.compile(r"https://github\.com/" + re.escape(own_repo) + r"/issues/([1-9][0-9]{0,9})(?![0-9])", re.I)
        ids = set()
        for c in candidates:
            if isinstance(c, dict):
                for value in (c.get("reason"), c.get("consent_issue")):
                    if isinstance(value, str):
                        ids.update(pattern.findall(value))
        for number in rotate(ids, MAX_REPOS, today):
            r, issue = monitor.api("/repos/" + own_repo + "/issues/" + number)
            consent[number] = dict(r, metadata=issue, decision="manual-review-only")
    if mode in ("weekly", "monthly"):
        for url in rotate(urls, MAX_SOURCES, today, cadence=7):
            sources[url], _ = monitor.get(url)
        endpoints = {item for url in urls if (item := adapter(url))}
        for kind, endpoint in rotate(endpoints, 30, today, cadence=7):
            r, data = monitor.get(endpoint, adapter_kind=kind)
            registries[endpoint] = dict(r, kind=kind, metadata=data)
    candidate_report = inspect_candidates(entries, candidates, config, monitor, today, mode, repo_key, rotate, adapter)
    discovery = candidate_report["discovery"]
    return {"mode": mode, "kind": config["kind"], "entries": len(entries),
            "repository_total": len(keys), "source_total": len(urls),
            "repositories": observations, "releases": releases,
            "objective_proposals": proposals, "consent_issue_activity": consent,
            "sources": sources, "registries": registries, "discovery": discovery,
            "candidate_monitoring": candidate_report,
            "stale_evidence": review(entries, today)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("daily", "weekly", "monthly"), required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    entries, candidates, config = (load(n) for n in ("entries.json", "candidates.json", "config.json"))
    validate(entries, config)
    try:
        cache = json.loads(args.cache.read_text()) if args.cache.exists() else {}
        if not isinstance(cache, dict) or len(cache) > 10000 or any(not isinstance(v, dict) for v in cache.values()):
            cache = {}
    except (OSError, ValueError):
        cache = {}
    monitor = Monitor(cache, os.getenv("GITHUB_TOKEN", ""),
                      fetch=(lambda *a: (None, None, None)) if args.offline else request)
    report = build_report(entries, candidates, config, monitor,
                          datetime.now(ZoneInfo("Asia/Kolkata")).date(), args.mode,
                          os.getenv("GITHUB_REPOSITORY", ""))
    if args.probe:
        report["live_probes"] = {}
        result, data = monitor.api("/repos/octocat/Hello-World")
        report["live_probes"]["github"] = dict(result, metadata=data)
        for kind, url in (
            ("npm", "https://registry.npmjs.org/is-number/latest"),
            ("pypi", "https://pypi.org/pypi/idna/json"),
            ("crates", "https://crates.io/api/v1/crates/itoa"),
            ("formula", "https://formulae.brew.sh/api/formula/hello.json"),
            ("amo", "https://addons.mozilla.org/api/v5/addons/addon/ublock-origin/"),
            ("ha-manifest", "https://raw.githubusercontent.com/home-assistant/core/dev/homeassistant/components/demo/manifest.json"),
        ):
            result, data = monitor.get(url, adapter_kind=kind)
            report["live_probes"][kind] = dict(result, metadata=data)
        if config["kind"] == "extensions":
            report["optional_store_probes"] = {}
            for kind, ident in (("chrome-store", "aapbdbdomjkkjkaonfhkkikfgjllcleb"),
                                ("edge-store", "odfafepnkmbhccpbejgmiehpchacaeak")):
                result, data = monitor.get(store_endpoint(kind, ident), adapter_kind=kind)
                report["optional_store_probes"][kind] = dict(result, metadata=data)
                print("Store probe", kind, result["state"], result.get("http"))
        for kind, result in report["live_probes"].items():
            print("Live probe", kind, result["state"], result.get("http"))
    report["catalog_sha256"] = hashlib.sha256((ROOT / "data/entries.json").read_bytes()).hexdigest()
    report["base_sha"] = os.getenv("GITHUB_SHA", "")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if not args.offline:
        args.cache.parent.mkdir(parents=True, exist_ok=True)
        args.cache.write_text(json.dumps(cache, sort_keys=True), encoding="utf-8")
    print("Maintenance report generated; catalog and editorial decisions unchanged.")
    if args.probe and any(not x.get("metadata") for x in report["live_probes"].values()):
        raise SystemExit("One or more public endpoint probes unavailable; inspect artifact")


if __name__ == "__main__":
    main()
