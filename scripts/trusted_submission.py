"""Trusted-base, data-only review for append-only contributor catalog PRs.

Run this program from a trusted revision, never from a candidate PR checkout.
Infrastructure changes require separate maintainer review.
"""
import argparse
import json
import math
import re
import subprocess
from pathlib import Path

from validate import validate
from generate import render
import generate

MAX_BYTES = 16 * 1024 * 1024
CATALOG = "data/entries.json"
REVIEW_PATHS = frozenset({CATALOG, "data/config.json", "README.md", "docs/catalog.html"})


class ReviewError(ValueError):
    """Fixed, safe diagnostic; never includes contributor-supplied values."""
    def __init__(self, code, message, fix):
        super().__init__(message)
        self.code = code
        self.fix = fix


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], timeout=30)


def revision(repo, sha):
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Expected full commit SHA")
    if git(repo, "rev-parse", "--verify", sha + "^{commit}").decode().strip() != sha:
        raise ValueError("Commit identity mismatch")
    return sha


def blob(repo, sha, path):
    if path not in REVIEW_PATHS:
        raise ReviewError("TRUST002", "Unexpected review path", "Use only the fixed catalog paths.")
    # Read immutable Git objects, not candidate working-tree paths or symlink targets.
    tree = git(repo, "ls-tree", "-z", sha, "--", path).split(b"\0")
    rows = [row for row in tree if row]
    if len(rows) != 1:
        raise ValueError("Missing required regular file: " + path)
    meta, name = rows[0].split(b"\t", 1)
    mode, typ, oid = meta.decode("ascii").split()
    if name.decode("utf-8") != path or mode != "100644" or typ != "blob":
        raise ValueError("Unsafe file type: " + path)
    if int(git(repo, "cat-file", "-s", oid)) > MAX_BYTES:
        raise ValueError("Catalog file exceeds review limit: " + path)
    return git(repo, "cat-file", "blob", oid).decode("utf-8")


def strict_json(raw):
    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError("Duplicate JSON key")
            out[key] = value
        return out
    def reject(value):
        raise ValueError("Nonstandard JSON constant")
    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("Nonfinite JSON number")
        return number
    return json.loads(raw, object_pairs_hook=unique, parse_constant=reject, parse_float=finite)


def review(repo, base, head):
    base, head = revision(repo, base), revision(repo, head)
    if subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", base, head],
                      capture_output=True, timeout=30).returncode != 0:
        raise ReviewError("TRUST003", "Candidate does not contain current base; refresh merge candidate", "Update the branch and rerun checks.")
    changed = set(git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                      "--name-only", "-z", base, head).decode("utf-8").split("\0")) - {""}
    if CATALOG not in changed:
        return {"status": "maintainer-review", "additions": 0}
    allowed = {CATALOG, "README.md"}
    if hasattr(generate, "render_html"):
        allowed.add("docs/catalog.html")
    if changed - allowed:
        raise ReviewError("TRUST004", "Catalog submissions cannot modify infrastructure or policy", "Move code, config and workflow edits to a separate maintainer PR.")
    config = strict_json(blob(repo, base, "data/config.json"))
    old = strict_json(blob(repo, base, CATALOG))
    new = strict_json(blob(repo, head, CATALOG))
    try:
        validate(old, config)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as exc:
        raise ReviewError("TRUST005", "Trusted base catalog could not be validated", "Ask a maintainer to repair the base catalog.") from exc
    try:
        validate(new, config)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as exc:
        raise ReviewError("TRUST006", "Candidate catalog failed validation", "Run python scripts/validate.py locally; correct missing fields, duplicates, URLs or policy violations.") from exc
    # Append-only by value: no silently edited or deleted existing entries.
    key = lambda e: json.dumps(e, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    if not {key(e) for e in old} <= {key(e) for e in new}:
        raise ReviewError("TRUST007", "Existing entries changed or removed; maintainer review required", "Restore existing entries and submit corrections separately.")
    if len(new) <= len(old):
        raise ReviewError("TRUST008", "Submission adds no entries", "Add a new documented entry or request maintenance review.")
    if blob(repo, head, "README.md") != render(new, config):
        raise ReviewError("TRUST009", "Generated README is stale", "Run python scripts/generate.py and commit the generated output.")
    if hasattr(generate, "render_html") and blob(repo, head, "docs/catalog.html") != generate.render_html(new, config):
        raise ReviewError("TRUST009", "Generated HTML is stale", "Run python scripts/generate.py and commit the generated output.")
    return {"status": "catalog-validated", "additions": len(new) - len(old)}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True, type=Path)
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    args = p.parse_args()
    try:
        result = review(args.repo, args.base, args.head)
    except ReviewError as exc:
        print(json.dumps({"status": "rejected", "code": exc.code, "message": str(exc), "fix": exc.fix}, sort_keys=True))
        raise SystemExit(1) from None
    except (ValueError, TypeError, KeyError, OSError, OverflowError, RecursionError, subprocess.SubprocessError):
        print(json.dumps({"status": "rejected", "code": "TRUST001", "message": "Review data or Git object could not be safely verified", "fix": "Check regular files, valid JSON and current merge refs; ask a maintainer if unresolved."}, sort_keys=True))
        raise SystemExit(1) from None
    print(json.dumps(result, sort_keys=True))
    print("Data-only check; maintainer approval and current merge-candidate CI still required.")


if __name__ == "__main__":
    main()
