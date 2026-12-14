"""Trusted-base, data-only review for append-only contributor catalog PRs.

Run this program from a trusted revision, never from a candidate PR checkout.
Infrastructure changes require separate maintainer review.
"""
import argparse
import json
import re
import subprocess
from pathlib import Path

from validate import validate
from generate import render
import generate

MAX_BYTES = 16 * 1024 * 1024
CATALOG = "data/entries.json"


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], timeout=30)


def revision(repo, sha):
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Expected full commit SHA")
    if git(repo, "rev-parse", "--verify", sha + "^{commit}").decode().strip() != sha:
        raise ValueError("Commit identity mismatch")
    return sha


def blob(repo, sha, path):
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
    return json.loads(raw, object_pairs_hook=unique, parse_constant=reject)


def review(repo, base, head):
    base, head = revision(repo, base), revision(repo, head)
    if subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", base, head],
                      capture_output=True, timeout=30).returncode != 0:
        raise ValueError("Candidate does not contain current base; refresh merge candidate")
    changed = set(git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                      "--name-only", "-z", base, head).decode("utf-8").split("\0")) - {""}
    if CATALOG not in changed:
        return {"status": "maintainer-review", "additions": 0}
    allowed = {CATALOG, "README.md"}
    if hasattr(generate, "render_html"):
        allowed.add("docs/catalog.html")
    if changed - allowed:
        raise ValueError("Catalog submissions cannot modify infrastructure or policy")
    config = strict_json(blob(repo, base, "data/config.json"))
    old = strict_json(blob(repo, base, CATALOG))
    new = strict_json(blob(repo, head, CATALOG))
    validate(old, config)
    validate(new, config)
    # Append-only by value: no silently edited or deleted existing entries.
    key = lambda e: json.dumps(e, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    if not {key(e) for e in old} <= {key(e) for e in new}:
        raise ValueError("Existing entries changed or removed; maintainer review required")
    if len(new) <= len(old):
        raise ValueError("Submission adds no entries")
    if blob(repo, head, "README.md") != render(new, config):
        raise ValueError("Generated README is stale")
    if hasattr(generate, "render_html") and blob(repo, head, "docs/catalog.html") != generate.render_html(new, config):
        raise ValueError("Generated HTML is stale")
    return {"status": "catalog-validated", "additions": len(new) - len(old)}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True, type=Path)
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    args = p.parse_args()
    try:
        result = review(args.repo, args.base, args.head)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise SystemExit("Trusted submission rejected: " + str(exc))
    print(json.dumps(result, sort_keys=True))
    print("Data-only check; maintainer approval and current merge-candidate CI still required.")


if __name__ == "__main__":
    main()
