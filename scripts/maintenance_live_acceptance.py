"""Summarize actual discovery acceptance without exposing search result names."""
import json
import sys
from collections import Counter
from pathlib import Path


def summarize(report):
    queue = report["candidate_monitoring"]
    searches = queue["search_status"]
    result = {
        "mode": report["mode"], "candidate_count": queue["total"],
        "repository_states": dict(Counter(x["state"] for x in queue["repositories"].values())),
        "source_states": dict(Counter(x["state"] for x in queue["sources"].values())),
        "registry_states": dict(Counter(x["state"] for x in queue["registries"].values())),
        "search_pages": len(searches),
        "successful_search_pages": sum(x.get("http") in (200, 304) and x["state"] in
                                       ("baseline", "unchanged", "changed-review") for x in searches),
        "discovered_leads": len(queue["discovery"]),
    }
    return result


if __name__ == "__main__":
    summary = summarize(json.loads(Path(sys.argv[1]).read_text()))
    print("Live discovery acceptance:", json.dumps(summary, sort_keys=True))
    if summary["mode"] in ("weekly", "monthly") and not summary["successful_search_pages"]:
        raise SystemExit("No successful discovery page; inspect audit artifact")
