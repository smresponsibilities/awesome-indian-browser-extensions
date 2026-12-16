"""Prepare a review-only evidence ledger and safe, identity-bound star refresh.

No network. Publication is a separate trusted-main workflow job.
"""
import argparse
import copy
import hashlib
import json
import os
import re
from pathlib import Path

from autonomous_maintenance import objective, repo_key
from validate import ROOT, load, validate
from maintenance_candidates import candidate_url

LEDGER = ROOT / "docs/maintenance-review.json"


def stable_id(info):
    value = info.get("id")
    return str(value) if type(value) is int and value > 0 else None


def apply_stars(entries, config, report):
    result = copy.deepcopy(entries)
    if config["kind"] != "underrated":
        return result
    for entry in result:
        roots = {repo_key(u) for u in (entry.get("url"), entry.get("primary_source"))
                 if isinstance(u, str)} - {None}
        if len(roots) != 1:
            continue
        key = next(iter(roots))
        info = report.get("repositories", {}).get(key, {}).get("metadata")
        if not isinstance(info, dict):
            continue
        # A previously reviewed immutable ID is mandatory. Never trust name
        # equality alone, never silently bootstrap the ID from current API data.
        expected = entry["metadata"].get("repository_id")
        if not isinstance(expected, str) or not re.fullmatch(r"[1-9][0-9]{0,29}", expected) or expected != stable_id(info):
            continue
        proposed = objective(entry, key, info)
        if proposed:
            entry["metadata"]["stars_observed"] = proposed["stars_observed"]
            entry["status"] = proposed["status"]
    validate(result, config)
    return result


def review_records(entries, report):
    records = {}
    def add(kind, subject, value):
        row = {"type": kind, "subject": subject, "observation": value,
               "decision": "requires-human-review"}
        key = observation_id(row)
        records[key] = row

    for key, row in report.get("repositories", {}).items():
        info = row.get("metadata")
        if row.get("state") in ("redirect-review", "possible-missing"):
            add("repository-availability", key, row["state"])
        if not isinstance(info, dict):
            continue
        if info.get("archived") is True or info.get("disabled") is True:
            add("repository-status", key, {"archived": info.get("archived"), "disabled": info.get("disabled")})
        for e in entries:
            roots = {repo_key(u) for u in (e.get("url"), e.get("primary_source"))
                     if isinstance(u, str)} - {None}
            if key not in roots:
                continue
            expected = e.get("metadata", {}).get("license")
            observed = info.get("license")
            if isinstance(expected, str) and expected != observed:
                add("license-review", key, {"recorded": expected, "observed": observed})
            rid = e.get("metadata", {}).get("repository_id")
            if rid and rid != stable_id(info):
                add("repository-identity-review", key, {"recorded": rid, "observed": stable_id(info)})
    for key, row in report.get("releases", {}).items():
        if row.get("state") == "changed-review" and isinstance(row.get("metadata"), dict):
            add("release-review", key, row["metadata"])
    for key, row in report.get("sources", {}).items():
        if row.get("state") in ("changed-review", "redirect-review", "possible-missing"):
            add("source-review", key, {"state": row["state"], "digest": row.get("digest")})
    for key, row in report.get("registries", {}).items():
        if row.get("state") in ("changed-review", "redirect-review", "possible-missing"):
            add("registry-review", key, {"kind": row.get("kind"), "state": row["state"],
                                          "metadata": row.get("metadata"), "digest": row.get("digest")})
    for key, row in report.get("consent_issue_activity", {}).items():
        info = row.get("metadata")
        if isinstance(info, dict) and (info.get("state") == "closed" or
                (type(info.get("comments")) is int and info["comments"] > 0)):
            add("consent-response-review", key, {k: info.get(k) for k in ("state", "comments", "updated_at")})
    candidate = report.get("candidate_monitoring", {})
    for key, row in candidate.get("repositories", {}).items():
        info = row.get("metadata")
        if row.get("state") in ("redirect-review", "possible-missing"):
            add("candidate-repository-availability", key, row["state"])
        if isinstance(info, dict) and (info.get("archived") is True or info.get("disabled") is True):
            add("candidate-repository-status", key, {"archived": info.get("archived"), "disabled": info.get("disabled")})
    for key, row in candidate.get("releases", {}).items():
        if row.get("state") == "changed-review" and isinstance(row.get("metadata"), dict):
            add("candidate-release-review", key, row["metadata"])
    for key, row in candidate.get("sources", {}).items():
        if row.get("state") in ("changed-review", "redirect-review", "possible-missing"):
            add("candidate-source-review", key, {"state": row["state"], "digest": row.get("digest")})
    for key, row in candidate.get("registries", {}).items():
        if row.get("state") in ("changed-review", "redirect-review", "possible-missing"):
            add("candidate-registry-review", key, {"kind": row.get("kind"), "state": row["state"],
                "metadata": row.get("metadata"), "digest": row.get("digest")})
    # Stable discovery leads: stars and observation timestamps belong in
    # the transient report, not the persistent identity ledger.
    for row in candidate.get("discovery", []):
        if not isinstance(row, dict) or row.get("decision") != "unreviewed-search-result":
            continue
        name, ident = row.get("repository"), row.get("repository_id")
        if (not isinstance(name, str) or type(ident) is not int or not 0 < ident < 10**30
                or repo_key("https://github.com/" + name) != name):
            continue
        add("candidate-discovery-review", name, {"repository_id": ident,
            "scope": "unverified-repository-lead"})
    # Staleness is a stable review condition, not a new observation every day.
    # Never publish unadmitted personal resume URLs in a new artifact.
    if report.get("kind") != "resumes":
        for row in candidate.get("stale", []):
            if isinstance(row, dict) and row.get("review") == "candidate-evidence-recheck":
                url = candidate_url(row.get("url"))
                if url:
                    add("candidate-freshness-review", url, "evidence-recheck-required")
    admitted = {e.get("url") for e in entries}
    for row in report.get("stale_evidence", []):
        if isinstance(row, dict) and row.get("review") == "refresh-required":
            url = candidate_url(row.get("url"))
            if url and url in admitted:
                add("catalog-freshness-review", url, "evidence-refresh-required")
    for p in report.get("objective_proposals", []):
        # Without a reviewed stable ID, all star proposals require human review.
        e = next((e for e in entries if e["url"] == p["url"]), None)
        info = report.get("repositories", {}).get(p["repository"], {}).get("metadata")
        if e and isinstance(info, dict) and (stable_id(info) is None or e["metadata"].get("repository_id") != stable_id(info)):
            add("star-refresh-review", p["repository"], p)
    return records


MAX_LEDGER_BYTES = 8 * 1024 * 1024
MAX_LEDGER_RECORDS = 5000


def observation_id(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=True,
                                     allow_nan=False).encode()).hexdigest()


def validate_ledger(rows):
    if not isinstance(rows, dict) or len(rows) > MAX_LEDGER_RECORDS:
        raise ValueError("Invalid ledger; maintainer review required")
    for key, value in rows.items():
        if (not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key)
                or not isinstance(value, dict)
                or set(value) != {"type", "subject", "observation", "decision"}
                or value.get("decision") != "requires-human-review"
                or not isinstance(value.get("type"), str)
                or not isinstance(value.get("subject"), str)
                or not value["type"] or len(value["type"]) > 100
                or not value["subject"] or len(value["subject"]) > 4096
                or key != observation_id(value)):
            raise ValueError("Invalid ledger entry or observation identity")
    return rows


def encode_ledger(rows):
    validate_ledger(rows)
    text = json.dumps(rows, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n"
    if len(text.encode("utf-8")) > MAX_LEDGER_BYTES:
        raise ValueError("Review ledger byte limit; archive with maintainer approval")
    return text


def ledger_capacity(rows):
    """Report exact usage; warn at 80% without discarding observations."""
    encoded = encode_ledger(rows)
    count = len(rows)
    size = len(encoded.encode("utf-8"))
    return {"records": count, "record_limit": MAX_LEDGER_RECORDS,
            "bytes": size, "byte_limit": MAX_LEDGER_BYTES,
            "warning": count * 5 >= MAX_LEDGER_RECORDS * 4
                       or size * 5 >= MAX_LEDGER_BYTES * 4}


def merge_ledger(old, new):
    validate_ledger(old)
    validate_ledger(new)
    result = dict(old)
    for key, value in new.items():
        if key in result and result[key] != value:
            raise ValueError("Observation identity collision")
        result[key] = value
    if len(result) > MAX_LEDGER_RECORDS:
        raise ValueError("Review ledger full; archive with maintainer approval")
    encode_ledger(result)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--mode", choices=("stars", "review"), required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    raw = (ROOT / "data/entries.json").read_bytes()
    report = json.loads(args.report.read_text())
    if report.get("base_sha") != os.getenv("GITHUB_SHA", "") or report.get("catalog_sha256") != hashlib.sha256(raw).hexdigest():
        raise SystemExit("Report does not match this exact catalog and commit")
    entries, config = load("entries.json"), load("config.json")
    validate(entries, config)
    if args.mode == "stars":
        refreshed = apply_stars(entries, config, report)
        if args.write and refreshed != entries:
            (ROOT / "data/entries.json").write_text(json.dumps(refreshed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print("Objective star changes:", sum(a != b for a, b in zip(entries, refreshed)))
    else:
        prior = json.loads(LEDGER.read_text()) if LEDGER.exists() else {}
        updated = merge_ledger(prior, review_records(entries, report))
        if args.output:
            args.output.write_text(encode_ledger(updated), encoding="utf-8")
        print("New review observations:", len(updated) - len(prior))
        capacity = ledger_capacity(updated)
        print("Review ledger capacity:", json.dumps(capacity, sort_keys=True))
        if capacity["warning"]:
            print("WARNING: review ledger >=80% capacity; export verified archive and request maintainer retention review")


if __name__ == "__main__":
    main()
