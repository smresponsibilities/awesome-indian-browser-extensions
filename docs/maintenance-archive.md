# Offline ledger archive export

The review ledger is append-only and capped at 5,000 records / 8 MiB. Do not
delete or truncate historical review observations automatically.

For a maintainer-approved **backup** before the limit is reached:

```sh
python3 scripts/maintenance_archive.py --ledger docs/maintenance-review.json --output-dir /tmp/maintenance-review-backup
python3 -m unittest discover -s tests -p 'test_maintenance_archive.py' -v
```

The utility exports deterministic shards of at most 1,000 records, each with
a SHA-256 digest and a manifest recording counts. It verifies a full round
trip and refuses to overwrite an existing archive. The source ledger remains
unchanged. Store the archive outside the repo using an approved retention
process. Export is **not** a replacement for maintainer-approved resolution,
retention, or deletion, and it does not increase the active ledger cap.
