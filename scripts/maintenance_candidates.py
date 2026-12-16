"""Bounded research-queue monitoring; discovery is never admission or consent."""
import re
from datetime import date
from urllib.parse import urlencode, urlsplit

from validate import safe_url

ACTIVE = frozenset({"under-review", "requires-manual-verification", "pending", "approved"})
SEARCH = {
    "underrated": ("topic:india stars:0..99", "india in:description stars:0..99"),
    "portfolios": ("topic:india topic:portfolio", "india in:description topic:portfolio"),
    "desktop": ("topic:india topic:desktop-app", "india in:description topic:tauri",
                "india in:description topic:electron"),
    "accessibility": ("topic:india topic:accessibility", "india in:description topic:accessibility"),
    "extensions": ("topic:india topic:browser-extension", "india in:description topic:chrome-extension"),
    "profiles": ("topic:india topic:github-profile", "india in:description topic:github-profile-readme"),
    # Do not discover or download individual resume documents. Template
    # repositories are contextual leads only; an individual's opt-in is separate.
    "resumes": ("topic:india topic:resume-template", "india in:description topic:resume-template"),
    "billing": ("topic:india topic:billing", "india in:description topic:payments"),
    "isp": ("india broadband in:name,description", "india isp in:name,description",
            "topic:india topic:networking"),
    "home-assistant": ("topic:india topic:home-assistant", "india in:description topic:home-assistant"),
}


def candidate_url(value):
    if not isinstance(value, str):
        return None
    try:
        p, _ = safe_url(value)
        # Do not request tokenized links, private-looking resources, or
        # arbitrary URLs embedded in free-text reasons.
        if p.query or p.fragment:
            return None
        return value
    except (ValueError, TypeError, UnicodeError):
        return None


def inspect_candidates(entries, candidates, config, monitor, today, mode, repo_key, rotate, adapter):
    kind = config["kind"]
    active = [c for c in candidates if isinstance(c, dict) and c.get("status") in ACTIVE]
    known = {repo_key(u) for e in entries for u in (e.get("url"), e.get("primary_source"), *e.get("sources", []))
             if isinstance(u, str)}
    known.update(repo_key(c["url"]) for c in candidates if isinstance(c, dict) and isinstance(c.get("url"), str))
    known.discard(None)
    admitted = {u for e in entries for u in (e.get("url"), e.get("primary_source"), e.get("affiliation_source"), *e.get("sources", []))
                if isinstance(u, str)}
    admitted_roots = {repo_key(u) for u in admitted} - {None}
    rejected = {u for c in candidates if isinstance(c, dict) and c.get("status") == "rejected"
                and (u := candidate_url(c.get("url")))}
    rejected_roots = {repo_key(u) for u in rejected} - {None}
    urls = {u for c in active if (u := candidate_url(c.get("url"))) and u not in admitted
            and u not in rejected and repo_key(u) not in rejected_roots}
    # Resume queues can hold personal documents. Do not fetch any candidate
    # source or repository until explicit admission and consent.
    roots = ({repo_key(u) for u in urls} - {None} - admitted_roots) if kind != "resumes" else set()
    observations, releases, sources, registries, stale, discovery, search_status = {}, {}, {}, {}, [], [], []
    for key in rotate(roots, 20, today):
        result, info = monitor.api("/repos/" + key)
        observations[key] = dict(result, metadata=info)
        if info:
            result, data = monitor.api("/repos/" + key + "/releases/latest")
            releases[key] = dict(result, metadata=data)
    for c in active:
        u = candidate_url(c.get("url"))
        try:
            age = (today - date.fromisoformat(c.get("checked_on", ""))).days
        except (ValueError, TypeError):
            age = None
        if u in urls and (age is None or age < 0 or age > 90):
            if kind == "resumes":
                stale.append({"review": "candidate-evidence-recheck"})
            else:
                stale.append({"url": u, "age_days": age, "review": "candidate-evidence-recheck"})
    if mode in ("weekly", "monthly"):
        if kind != "resumes":
            for u in rotate(urls, 20, today, cadence=7):
                sources[u], _ = monitor.get(u)
            endpoints = {item for u in urls if (item := adapter(u))}
            for adapter_kind, endpoint in rotate(endpoints, 10, today, cadence=7):
                result, data = monitor.get(endpoint, adapter_kind=adapter_kind)
                registries[endpoint] = dict(result, kind=adapter_kind, metadata=data)
        queries = SEARCH.get(kind, ())
        if queries:
            # Rotate queries; use the second request for a different query if
            # the first page is sparse. Never exceed two search requests.
            query_index = (today.toordinal() // 7) % len(queries)
            page = 1
            seen_ids = {x["metadata"]["id"] for x in observations.values()
                        if isinstance(x.get("metadata"), dict) and type(x["metadata"].get("id")) is int}
            # Include already cached admitted IDs where available is handled by
            # canonical-name dedup; an unverified alias remains a review lead.
            for attempt in range(2):
                params = urlencode({"q": queries[query_index] + " archived:false fork:false", "sort": "updated",
                                    "per_page": 30, "page": page})
                state, found = monitor.api("/search/repositories?" + params)
                search_status.append({"page": page, "query_index": query_index,
                                      "result_count": min(len(found), 30) if isinstance(found, list) else None,
                                      "state": state.get("state"), "http": state.get("http")})
                if not isinstance(found, list):
                    break
                for item in found[:30]:
                    if not isinstance(item, dict):
                        continue
                    name = item.get("full_name")
                    ident = item.get("id")
                    stars = item.get("stars")
                    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", name):
                        continue
                    key = repo_key("https://github.com/" + name)
                    if not key or type(ident) is not int or ident <= 0 or type(stars) is not int or stars < 0:
                        continue
                    if key in known or ident in seen_ids or (kind == "underrated" and stars >= 100):
                        continue
                    known.add(key)
                    seen_ids.add(ident)
                    discovery.append({"repository": key, "repository_id": ident, "stars": stars,
                                      "decision": "unreviewed-search-result"})
                if len(found) < 30:
                    if len(queries) < 2:
                        break
                    query_index = (query_index + 1) % len(queries)
                    page = 1
                else:
                    page = 2
    return {"total": len(candidates), "active": len(active), "repository_total": len(roots),
            "source_total": 0 if kind == "resumes" else len(urls),
            "repositories": observations, "releases": releases, "sources": sources,
            "registries": registries, "stale": stale, "discovery": discovery, "search_status": search_status}
