"""Discover current main-target PR identities using read-only API access."""
import json
import os
from contributor_feedback import API, REPO, SHA, Unavailable

LIMIT = 50


def discover(api, repo, base, deferred=None):
    if not isinstance(repo, str) or not REPO.fullmatch(repo) or repo.split("/")[1] in (".", ".."):
        raise Unavailable("Invalid repository identity")
    if not isinstance(base, str) or not SHA.fullmatch(base):
        raise Unavailable("Invalid base identity")
    prefix = "/repos/" + repo

    def current():
        branch = api.request("GET", prefix + "/branches/main")
        if not isinstance(branch, dict) or branch.get("name") != "main":
            raise Unavailable("Unexpected branch response")
        if (branch.get("commit") or {}).get("sha") != base:
            raise Unavailable("Main advanced; rerun refresh")

    current()
    rows = api.request("GET", prefix + "/pulls?state=open&base=main&per_page=51&page=1")
    if not isinstance(rows, list) or len(rows) > LIMIT:
        raise Unavailable("Open PR refresh limit exceeded; review manually")
    result, seen = [], set()
    for row in rows:
        try:
            number = row["number"]
            head = row["head"]["sha"]
            target = row["base"]
            valid = (type(number) is int and 0 < number < 2**31 and number not in seen
                     and isinstance(head, str) and SHA.fullmatch(head)
                     and row["state"] == "open" and target["ref"] == "main"
                     and target["repo"]["full_name"].lower() == repo.lower()
                     and isinstance(target["sha"], str) and SHA.fullmatch(target["sha"]))
        except (TypeError, KeyError, AttributeError):
            valid = False
        if not valid:
            raise Unavailable("Invalid or stale PR identity; rerun refresh")
        seen.add(number)
        if target["sha"] != base:
            # Defer stale PRs; never approve them or block unrelated current PRs.
            if deferred is not None:
                deferred.append(number)
            continue
        result.append({"number": number, "base": base, "head": head})
    current()
    return {"include": sorted(result, key=lambda row: row["number"])}


def main():
    try:
        deferred = []
        matrix = discover(API(os.environ.get("GITHUB_TOKEN")), os.environ.get("REPO"), os.environ.get("BASE_SHA"), deferred)
        if deferred:
            stale = ", ".join(map(str, sorted(deferred)))
            print("Deferred stale PR identities (not approved): " + stale)
            summary = os.environ.get("GITHUB_STEP_SUMMARY")
            if summary:
                with open(summary, "a", encoding="utf-8") as out:
                    out.write("Deferred stale contributor PR identities (not approved): " + stale + "\\n")
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write("matrix=" + json.dumps(matrix, separators=(",", ":")) + "\n")
            output.write("count=" + str(len(matrix["include"])) + "\n")
    except Unavailable as exc:
        print("Contributor refresh discovery unavailable: " + str(exc) + ".")
        raise SystemExit(1) from None
    except (OSError, KeyError, TypeError, ValueError):
        print("Contributor refresh discovery unavailable; check runner output and configuration.")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
