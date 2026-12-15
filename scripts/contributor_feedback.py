"""Trusted-only contributor feedback. No candidate code or arbitrary URLs."""
import argparse
import json
import os
import re
import urllib.error
import urllib.request
from urllib.parse import quote

MARKER = "<!-- directory-trusted-review:v1 -->"
BOT = "github-actions[bot]"
SHA = re.compile(r"[0-9a-f]{40}")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+")
MESSAGES = {
    "TRUST001": "Review data or Git objects could not be verified. Check the merge ref and valid JSON; ask a maintainer if unresolved.",
    "TRUST002": "Unexpected review path. Use only the documented catalog paths.",
    "TRUST003": "The merge candidate is stale. Update your branch and rerun checks.",
    "TRUST004": "Catalog submissions cannot modify infrastructure or policy. Move code and configuration changes into a separate maintenance PR.",
    "TRUST005": "The trusted base catalog needs maintainer repair.",
    "TRUST006": "Candidate validation failed. Run python scripts/validate.py and fix missing fields, duplicates, URLs or policy violations.",
    "TRUST007": "Existing entries changed or disappeared. Restore them and request corrections separately.",
    "TRUST008": "No new entries were added. Add a documented entry or request maintenance review.",
    "TRUST009": "Generated catalog output is stale. Run python scripts/generate.py and commit its output.",
}


class Unavailable(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class API:
    def __init__(self, token):
        if not token:
            raise Unavailable("Missing integration credential")
        self.token = token
        self.opener = urllib.request.build_opener(NoRedirect())

    def request(self, method, path, body=None):
        if method not in {"GET", "POST", "PATCH", "DELETE"} or not path.startswith("/repos/"):
            raise Unavailable("Invalid API operation")
        req = urllib.request.Request("https://api.github.com" + path,
            data=None if body is None else json.dumps(body).encode("utf-8"),
            headers={"Authorization": "Bearer " + self.token,
                     "Accept": "application/vnd.github+json",
                     "Content-Type": "application/json",
                     "X-GitHub-Api-Version": "2022-11-28",
                     "User-Agent": "directory-trusted-review"}, method=method)
        try:
            with self.opener.open(req, timeout=15) as response:
                raw = response.read(4 * 1024 * 1024 + 1)
                if len(raw) > 4 * 1024 * 1024:
                    raise Unavailable("API response exceeds review limit")
                if method == "DELETE" and not raw:
                    return {}
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            # Never echo API response bodies, retry writes, or infer eligibility.
            if exc.code in (403, 429):
                raise Unavailable("API rate limited or forbidden") from None
            raise Unavailable("API request unavailable") from None
        except (OSError, ValueError):
            raise Unavailable("API request unavailable") from None


def message(status, code, head, base):
    if not SHA.fullmatch(head) or not SHA.fullmatch(base):
        raise Unavailable("Invalid review identity")
    if status == "catalog-validated":
        detail = "Data-only catalog checks passed. Maintainer approval and current merge-candidate CI remain required."
    elif status == "maintainer-review":
        detail = "This is not an append-only catalog submission. A maintainer must review the changes."
    elif status == "rejected" and code in MESSAGES:
        detail = code + ": " + MESSAGES[code]
    else:
        detail = "The current merge candidate could not be verified. Retry checks or request maintainer review."
    return "\n".join((MARKER, "### Trusted contributor review",
                       "Reviewed head: " + head, "Reviewed base: " + base, "", detail,
                       "", "This report is not admission or merge approval."))



# Fixed advisory namespace. Labels never confer acceptance or merge permission.
LABELS = {
    "catalog-validated": ("directory-review: data checks passed", "1d76db"),
    "rejected": ("directory-review: needs fixes", "d93f0b"),
    "maintainer-review": ("directory-review: manual review", "fbca04"),
    "unavailable": ("directory-review: unavailable", "c5def5"),
}
LABEL_DESCRIPTION = "Managed advisory directory review; not approval."


def label_index(api, endpoint):
    result = {}
    for page in range(1, 21):
        batch = api.request("GET", endpoint + "?per_page=100&page=" + str(page))
        if not isinstance(batch, list) or len(batch) > 100:
            raise Unavailable("Invalid label list")
        for row in batch:
            if not isinstance(row, dict) or not isinstance(row.get("name"), str):
                raise Unavailable("Invalid label record")
            key = row["name"].casefold()
            if key in result:
                raise Unavailable("Duplicate label record")
            result[key] = row
        if len(batch) < 100:
            return result
    raise Unavailable("Label pagination limit reached")


def reconcile_labels(api, prefix, number, current, status, code):
    if status not in LABELS or (status == "rejected" and code not in MESSAGES):
        status = "unavailable"
    desired, color = LABELS[status]
    owned = {name for name, _ in LABELS.values()}
    endpoint = prefix + "/issues/" + str(number) + "/labels"
    definitions = label_index(api, prefix + "/labels")
    applied = label_index(api, endpoint)
    # Refuse to take over an existing label with a conflicting definition.
    for name in owned:
        for index in (definitions, applied):
            row = index.get(name)
            if row is not None and (row["name"] != name or row.get("description") != LABEL_DESCRIPTION):
                raise Unavailable("Managed label namespace collision")
    if not current():
        return "stale"
    if desired not in definitions:
        if desired in applied:
            raise Unavailable("Inconsistent label definition")
        api.request("POST", prefix + "/labels",
                    {"name": desired, "color": color, "description": LABEL_DESCRIPTION})
    # Remove only explicitly owned advisory labels. Never replace the complete
    # set, delete a repository label, or retry an ambiguous write automatically.
    for name in sorted((owned & applied.keys()) - {desired}):
        if not current():
            return "stale"
        api.request("DELETE", endpoint + "/" + quote(name, safe=""))
    if desired not in applied:
        if not current():
            return "stale"
        api.request("POST", endpoint, {"labels": [desired]})
    if not current():
        return "stale"
    final = label_index(api, endpoint)
    if (owned & final.keys()) != {desired} or final[desired].get("description") != LABEL_DESCRIPTION:
        raise Unavailable("Managed label state could not be verified")
    return "reconciled" if current() else "stale"

def reconcile(api, repo, number, base, head, status, code="", manage_labels=False):
    if (not isinstance(repo, str) or not REPO.fullmatch(repo) or repo.split("/")[1] in (".", "..")
            or type(number) is not int or not 0 < number < 2**31):
        raise Unavailable("Invalid repository or PR identity")
    if not SHA.fullmatch(base) or not SHA.fullmatch(head):
        raise Unavailable("Invalid commit identity")
    prefix = "/repos/" + repo
    def current():
        pr = api.request("GET", prefix + "/pulls/" + str(number))
        try:
            return (pr["number"] == number and pr["state"] == "open"
                    and pr["base"]["repo"]["full_name"].lower() == repo.lower()
                    and pr["base"]["ref"] == "main"
                    and pr["base"]["sha"] == base and pr["head"]["sha"] == head)
        except (KeyError, TypeError, AttributeError):
            return False
    if not current():
        return "stale"
    desired = message(status, code, head, base)
    owned = []
    endpoint = prefix + "/issues/" + str(number) + "/comments"
    for page in range(1, 21):
        batch = api.request("GET", endpoint + "?per_page=100&page=" + str(page))
        if not isinstance(batch, list) or len(batch) > 100:
            raise Unavailable("Invalid comment list")
        for item in batch:
            if not isinstance(item, dict):
                raise Unavailable("Invalid comment record")
            user = item.get("user") or {}
            if not isinstance(user, dict):
                raise Unavailable("Invalid comment author")
            body = item.get("body")
            if user.get("login") == BOT and user.get("type") == "Bot" and isinstance(body, str) and body.startswith(MARKER + "\n"):
                ident = item.get("id")
                if type(ident) is not int or ident < 1:
                    raise Unavailable("Invalid comment identity")
                owned.append(item)
        if len(batch) < 100:
            break
    else:
        raise Unavailable("Comment pagination limit reached")
    if len(owned) > 1:
        raise Unavailable("Multiple managed comments require maintainer review")
    if owned and owned[0]["body"] == desired:
        result = "unchanged"
    else:
        if not current():
            return "stale"
        if owned:
            api.request("PATCH", prefix + "/issues/comments/" + str(owned[0]["id"]), {"body": desired})
            result = "updated"
        else:
            api.request("POST", endpoint, {"body": desired})
            result = "created"
    if manage_labels and reconcile_labels(api, prefix, number, current, status, code) == "stale":
        return "stale"
    return result if current() else "stale"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True)
    p.add_argument("--number", required=True, type=int)
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--status", required=True, choices=["catalog-validated", "maintainer-review", "rejected", "unavailable"])
    p.add_argument("--code", default="")
    a = p.parse_args()
    try:
        print(reconcile(API(os.environ.get("GITHUB_TOKEN")), a.repo, a.number,
                        a.base, a.head, a.status, a.code, manage_labels=True))
    except Unavailable as exc:
        print("Contributor feedback unavailable: " + str(exc))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
