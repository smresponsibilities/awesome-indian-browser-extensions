# Contributor review and maintainer acceptance

This guide describes the proposed infrastructure on the review branch. A green check validates structure and regression fixtures; it does not certify a real project, grant admission, or authorize a merge.

## Submit one documented change

1. Read [inclusion criteria](inclusion-criteria.md) and [research methodology](research-methodology.md). Search existing entries, candidates and open submissions.
2. Supply dated public evidence and the exact category-specific fields in `data/config.json` and `data/schema.json`. Do not fabricate test results, consent, affiliation or license claims.
3. Add only your proposed record to `data/entries.json`. Do not edit existing records or alter validation scripts, configuration or workflows in a catalog submission. Request corrections or policy changes in a separate maintenance PR.
4. Generate the catalog and run checks from the repository root:

```sh
python3 scripts/validate.py
python3 scripts/generate.py
python3 scripts/generate.py --check
python3 -m unittest discover -s tests -v
```

On directories with a static preview, the generator also updates `docs/catalog.html`. Commit the generated files with the JSON change. Do not edit generated output directly. Synthetic fixtures are test data, not approved entries.

5. Open a draft PR, describe the evidence and limitations, and request maintainer review. If another submission lands first, update your branch, resolve conflicts in the JSON, regenerate outputs and rerun checks. Never overwrite existing entries or force-push someone else's branch.

## Diagnose checks

| Diagnostic | Meaning | Next step |
| --- | --- | --- |
| TRUST001 | Review data or Git objects unavailable or invalid | Check JSON, file types and merge ref; ask a maintainer if unresolved. |
| TRUST002 | Unexpected review path | Keep changes within documented catalog paths. |
| TRUST003 | Stale candidate | Update from current main and rerun checks. |
| TRUST004 | Infrastructure/policy changed with catalog | Separate the changes into maintenance and catalog PRs. |
| TRUST005 | Base catalog invalid | Maintainer repairs base; do not work around the gate. |
| TRUST006 | Candidate validation failed | Run the validator; correct required fields, duplicates or unsafe URLs. |
| TRUST007 | Existing records changed or removed | Restore old records; request corrections separately. |
| TRUST008 | No new entry | Add a documented entry or use maintenance review. |
| TRUST009 | Generated output stale | Regenerate and commit generated files. |

A missing merge ref or API failure can produce an unavailable result rather than a specific catalog error. HTTP 401, 403, 429 and temporary server errors are not eligibility decisions. Never share credentials to unblock review. A feedback comment identifies both the reviewed base and head; compare both identities with the current PR and Checks tab before relying on it. Bot comments are advisory and may fail independently of catalog validation.

## Maintainer merge gate

- Confirm the PR is the intended proposal and that the diff contains no unintended catalog or infrastructure changes.
- Independently verify real-world evidence, duplicates, consent where applicable, license scope and policy-specific requirements. Synthetic tests do not prove these claims.
- Confirm current head and merge-candidate CI, including generated-file checks, seeded submissions, Git conflict tests and feedback simulations. Do not rely on historical green checks.
- Enable protection for main: require PRs, prevent deletion and force pushes, require the actual current CI check and an up-to-date branch. Choose reviewer requirements appropriate to the actual maintainers. Do not require a check that has not been observed on the base branch. Verify settings after saving.
- Owner approval is required before merging. Infrastructure-only proposals and empty catalogs are not launch approval.
- After the owner merges the initial trusted infrastructure, confirm main CI and test a disposable contributor PR (with separately approved scope). Verify the read-only gate, isolated feedback job, comment ownership and recovery, and stale-event rejection. Only then consider requiring any applicable trusted check; never assume a pull_request_target check is attached to the contributor head.
- Review scheduled link/freshness output manually; do not automatically delete entries or approve submissions.

## Trust and limitations

The trusted review reads immutable Git blobs using code from the base revision. The separate feedback job uses only the trusted base and bounded status/code outputs; it never checks out candidate code. The workflow is proposed on a draft branch and does not activate for live contributor PRs until installed on main. Local Git and mocked API tests are not proof of live GitHub comment delivery. Keep required checks, branch protection, review and publication decisions separate. No tests can establish all possible edge cases.

## Managed advisory labels

The feedback workflow manages only four labels: `directory-review: data checks passed`, `directory-review: needs fixes`, `directory-review: manual review` and `directory-review: unavailable`. It preserves unrelated labels and never replaces the entire label set. The fixed label description identifies the reserved namespace; conflicting existing definitions require maintainer review. Labels are advisory and do not confer admission or merge approval.

The job verifies current PR identity before writes, stops on stale events, and verifies the final managed label state. GitHub comment and label writes are not atomic; an API failure can leave a partial update. Rerun against the current PR to reconcile it without duplicating the comment. No automatic write retries or repository-label deletions are performed. The pilot uses mocked API tests; live delivery still requires installation on main and post-merge acceptance.

A main-branch change can invalidate earlier advisory feedback even when the contributor head is unchanged. The comment records both revisions; a label alone cannot establish freshness. Re-run the review on the current merge candidate and check both revisions before relying on its result. The proposed main-push refresh discovers at most 50 current open main-target PRs and runs the existing trusted review in a bounded matrix. It uses a read-only discovery job and the existing separated review/feedback jobs. Manual dispatch from main can retry unavailable merge candidates. Discovery stops on invalid identities, a changed main, or more than 50 PRs; maintainers must review the backlog manually. A failed or stale per-PR refresh does not approve or merge any contribution. This workflow is not active until installed on main.

Trusted checkouts are pinned to GitHub's event revision (`github.sha`), never to a reusable-workflow input. The input base must match the trusted main event SHA; direct pull-request-target events must match the event's base SHA. A mismatch skips the jobs rather than checking out a supplied revision. The shell also verifies the checked-out SHA before review or feedback. Re-run against current main when the event becomes stale.
