"""Publish only a generated review ledger to a dedicated bot branch.

Called from trusted scheduled main, after the read-only audit. No external page
content is executed, no catalog paths are staged, no force push or mentions.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from maintenance_publish import MAX_LEDGER_BYTES, encode_ledger, merge_ledger, review_records
from validate import ROOT, load, validate

BRANCH = "automation/maintenance-review"
LEDGER = "docs/maintenance-review.json"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
BOT_LOGIN = {"github-actions[bot]", "app/github-actions", "github-actions"}
MESSAGE = "chore: record automated maintenance review observations"
MERGE_MESSAGE = "chore: synchronize maintenance review with main"


def command(*args, allow_failure=False):
    p = subprocess.run(args, cwd=ROOT, text=True, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=90, check=False)
    if p.returncode and not allow_failure:
        # Avoid reflecting untrusted repository or remote response text.
        raise RuntimeError("Maintenance publication command failed: " + args[0])
    return p


def git(*args):
    return command("git", *args).stdout.strip()


def ledger():
    path = ROOT / LEDGER
    if path.parent.is_symlink() or path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Unsafe ledger file")
    if not path.exists():
        return {}
    if path.stat().st_size > MAX_LEDGER_BYTES:
        raise ValueError("Ledger exceeds review limit")
    return merge_ledger({}, json.loads(path.read_text(encoding="utf-8")))


def classify_prs(rows, owner, branch_exists):
    if not isinstance(rows, list) or len(rows) >= 100:
        raise ValueError("Unexpected or truncated PR list")
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("Unexpected PR record")
    matching = [x for x in rows if x.get("headRefName") == BRANCH]
    opened = [x for x in matching if x.get("state") == "OPEN"]
    if len(opened) > 1:
        raise ValueError("Duplicate managed PRs; maintainer review required")
    if opened:
        row = opened[0]
        if (not branch_exists or row.get("isCrossRepository") is not False
                or (row.get("headRepositoryOwner") or {}).get("login", "").lower() != owner.lower()
                or (row.get("author") or {}).get("login") not in BOT_LOGIN):
            raise ValueError("Managed PR identity conflict")
        return "open"
    if matching and matching[0].get("state") == "CLOSED":
        return "closed-unmerged"
    return "new"


def publish(report_path, dry_run=False):
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    base = os.environ.get("GITHUB_SHA", "")
    if not re.fullmatch(r"smresponsibilities/[A-Za-z0-9_.-]+", repo) or not re.fullmatch(r"[0-9a-f]{40}", base):
        raise ValueError("Unexpected repository or revision")
    if git("rev-parse", "HEAD") != base or git("status", "--porcelain"):
        raise ValueError("Working tree does not match trusted base")
    raw = (ROOT / "data/entries.json").read_bytes()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if report.get("base_sha") != base or report.get("catalog_sha256") != hashlib.sha256(raw).hexdigest():
        raise ValueError("Report identity mismatch")
    entries, config = load("entries.json"), load("config.json")
    validate(entries, config)
    previous = ledger()
    new = review_records(entries, report)
    combined = merge_ledger(previous, new)
    if dry_run:
        print("Review PR dry run:", len(combined) - len(previous), "new observations")
        return

    # No writes if main changed since the trusted audit.
    current = git("ls-remote", "--heads", "origin", "refs/heads/main").split()
    if len(current) != 2 or current[0] != base:
        raise ValueError("Main advanced; defer review publication")
    remote = git("ls-remote", "--heads", "origin", "refs/heads/" + BRANCH).split()
    if remote and (len(remote) != 2 or not re.fullmatch(r"[0-9a-f]{40}", remote[0])):
        raise ValueError("Unexpected managed branch identity")
    if not remote and combined == previous:
        print("No new review observations.")
        return
    rows = json.loads(command("gh", "pr", "list", "--repo", repo, "--base", "main",
                              "--head", BRANCH, "--state", "all", "--limit", "100",
                              "--json", "number,state,headRefName,headRepositoryOwner,isCrossRepository,author").stdout)
    state = classify_prs(rows, repo.split("/")[0], bool(remote))
    if state == "closed-unmerged":
        raise ValueError("Maintainer closed the managed PR; archive its branch before resuming")
    git("config", "core.hooksPath", "/dev/null")
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", BOT_EMAIL)
    if remote:
        git("fetch", "--no-tags", "origin", "refs/heads/" + BRANCH)
        old = git("rev-parse", "FETCH_HEAD")
        if old != remote[0]:
            raise ValueError("Managed branch advanced; defer publication")
        if git("show", "-s", "--format=%ae%n%s", old) not in (
                BOT_EMAIL + "\n" + MESSAGE, BOT_EMAIL + "\n" + MERGE_MESSAGE):
            raise ValueError("Managed branch contains an unexpected author or commit")
        ancestor = git("merge-base", base, old)
        changed = set(git("diff", "--name-only", ancestor, old).splitlines())
        if changed - {LEDGER}:
            raise ValueError("Managed branch contains unrelated changes")
        git("checkout", "--detach", old)
        git("merge", "--no-edit", "-m", MERGE_MESSAGE, base)
        if set(git("diff", "--name-only", base, "HEAD").splitlines()) - {LEDGER}:
            raise ValueError("Managed branch contains unrelated changes after merge")
    current_ledger = ledger()
    combined = merge_ledger(current_ledger, combined)
    if combined != current_ledger:
        target = ROOT / LEDGER
        target.write_text(encode_ledger(combined), encoding="utf-8")
        git("add", "--", LEDGER)
        if set(git("diff", "--cached", "--name-only").splitlines()) != {LEDGER}:
            raise ValueError("Unexpected staged review paths")
        git("diff", "--cached", "--check")
        git("commit", "-m", MESSAGE)
    if set(git("diff", "--name-only", base, "HEAD").splitlines()) - {LEDGER}:
        raise ValueError("Unexpected publication diff")
    if not git("diff", "--name-only", base, "HEAD"):
        print("No review branch changes.")
        return
    # Recheck the base just before the external write; a non-force push also
    # refuses concurrent divergent updates to the managed branch.
    current = git("ls-remote", "--heads", "origin", "refs/heads/main").split()
    if len(current) != 2 or current[0] != base:
        raise ValueError("Main advanced; defer review publication")
    if not remote or git("rev-parse", "HEAD") != remote[0]:
        git("push", "origin", "HEAD:refs/heads/" + BRANCH)
    if state != "open":
        current = git("ls-remote", "--heads", "origin", "refs/heads/main").split()
        if len(current) != 2 or current[0] != base:
            raise ValueError("Main advanced before PR creation; retry on next audit")
        command("gh", "pr", "create", "--repo", repo, "--base", "main", "--head", BRANCH,
                "--title", "Automated maintenance observations — editorial review",
                "--body", "Machine-observed evidence only. Review the generated ledger and verify sources. No admission, removal, consent, price or compatibility decision is implied. Do not merge as a catalog correction.")
    print("Managed review PR reconciled.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    publish(args.report, args.dry_run)
