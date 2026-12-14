# Maintenance

The catalog JSON is canonical. Generate README and static preview deterministically. CI validates on pull requests and pushes. Scheduled link and freshness review runs on main only after merge; no automatic removal, no outreach, no tags. Evidence older than 90 days is flagged for human review. Check failed links manually; redirects and rate limits are not proof of removal. Keep draft PRs until owner review.

Follow the [maintainer merge gate and trusted review runbook](contributor-review.md#maintainer-merge-gate) before merging or publishing.
