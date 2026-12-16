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
        key = hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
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
    for p in report.get("objective_proposals", []):
        # Without a reviewed stable ID, all star proposals require human review.
        e = next((e for e in entries if e["url"] == p["url"]), None)
        info = report.get("repositories", {}).get(p["repository"], {}).get("metadata")
        if e and isinstance(info, dict) and (stable_id(info) is None or e["metadata"].get("repository_id") != stable_id(info)):
            add("star-refresh-review", p["repository"], p)
    return records


def merge_ledger(old, new):
    if not isinstance(old, dict) or len(old) > 5000:
        raise ValueError("Invalid ledger; maintainer review required")
    for key, value in old.items():
        if not re.fullmatch(r"[0-9a-f]{64}", key) or not isinstance(value, dict):
            raise ValueError("Invalid ledger entry")
    result = dict(old)
    for key, value in new.items():
        if key in result and result[key] != value:
            raise ValueError("Observation identity collision")
        result[key] = value
    if len(result) > 5000:
        raise ValueError("Review ledger full; archive with maintainer approval")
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
            args.output.write_text(json.dumps(updated, indent=2, sort_keys=True, ensure_ascii=True) + "\n")
        print("New review observations:", len(updated) - len(prior))


if __name__ == "__main__":
    main()
