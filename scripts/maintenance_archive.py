"""Offline, non-destructive archive export for the review-only ledger.

Never modifies the active ledger. Maintainers must separately approve retention,
archival and any deletion; this utility provides verified, deterministic evidence.
"""
import argparse
import hashlib
import json
from pathlib import Path

from maintenance_publish import LEDGER, encode_ledger, validate_ledger

SHARD_LIMIT = 1000


def archive(rows, destination):
    validate_ledger(rows)
    if destination.exists():
        raise ValueError("Archive destination already exists; refusing overwrite")
    ordered = sorted(rows.items())
    shards = []
    for offset in range(0, len(ordered), SHARD_LIMIT):
        chunk = dict(ordered[offset:offset + SHARD_LIMIT])
        data = encode_ledger(chunk).encode("utf-8")
        name = f"review-{offset // SHARD_LIMIT:04d}.json"
        shards.append((name, data))
    manifest = {"schema": 1, "records": len(rows), "shards": [
        {"file": name, "records": len(json.loads(data)),
         "sha256": hashlib.sha256(data).hexdigest()} for name, data in shards]}
    # Prepare and validate every byte before writing anything.
    verify(manifest, dict(shards), rows)
    destination.mkdir(parents=True, exist_ok=False)
    for name, data in shards:
        (destination / name).write_bytes(data)
    (destination / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def verify(manifest, blobs, expected=None):
    if manifest.get("schema") != 1 or type(manifest.get("records")) is not int:
        raise ValueError("Invalid archive manifest")
    combined = {}
    for i, part in enumerate(manifest.get("shards", [])):
        name = f"review-{i:04d}.json"
        if part.get("file") != name or name not in blobs:
            raise ValueError("Missing or reordered archive shard")
        data = blobs[name]
        if hashlib.sha256(data).hexdigest() != part.get("sha256"):
            raise ValueError("Archive digest mismatch")
        chunk = json.loads(data)
        validate_ledger(chunk)
        if len(chunk) != part.get("records") or len(chunk) > SHARD_LIMIT:
            raise ValueError("Invalid archive shard size")
        if set(combined).intersection(chunk):
            raise ValueError("Duplicate observation across shards")
        combined.update(chunk)
    if len(combined) != manifest["records"] or (expected is not None and combined != expected):
        raise ValueError("Archive record mismatch")
    return combined


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", type=Path, default=LEDGER)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.output_dir.resolve() == args.ledger.resolve():
        raise SystemExit("Archive destination must differ from source")
    rows = json.loads(args.ledger.read_text(encoding="utf-8"))
    manifest = archive(rows, args.output_dir)
    verify(manifest, {p["file"]: (args.output_dir / p["file"]).read_bytes()
                      for p in manifest["shards"]}, rows)
    print("Verified archival export:", manifest["records"], "records in",
          len(manifest["shards"]), "shards; active ledger unchanged")


if __name__ == "__main__":
    main()
