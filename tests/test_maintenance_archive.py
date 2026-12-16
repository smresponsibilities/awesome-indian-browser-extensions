import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from maintenance_archive import archive, verify
from maintenance_publish import observation_id


def row(i):
    x = {"type": "candidate-discovery-review", "subject": f"example/repo{i}",
         "observation": {"repository_id": i+1}, "decision": "requires-human-review"}
    return observation_id(x), x


class ArchiveTests(unittest.TestCase):
    def test_export_round_trip_and_non_destructive(self):
        rows = dict(row(i) for i in range(2501))
        original = json.dumps(rows, sort_keys=True)
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "archive"
            manifest = archive(rows, path)
            self.assertEqual([x["records"] for x in manifest["shards"]], [1000, 1000, 501])
            blobs = {x["file"]: (path / x["file"]).read_bytes() for x in manifest["shards"]}
            self.assertEqual(verify(manifest, blobs, rows), rows)
            self.assertEqual(json.dumps(rows, sort_keys=True), original)
            with self.assertRaises(ValueError):
                archive(rows, path)

    def test_corruption_and_missing_shard_rejected(self):
        rows = dict(row(i) for i in range(1001))
        with tempfile.TemporaryDirectory() as root:
            manifest = archive(rows, Path(root) / "archive")
            blobs = {x["file"]: (Path(root) / "archive" / x["file"]).read_bytes()
                     for x in manifest["shards"]}
            broken = dict(blobs)
            broken["review-0000.json"] += b" "
            with self.assertRaisesRegex(ValueError, "digest"):
                verify(manifest, broken)
            with self.assertRaisesRegex(ValueError, "Missing"):
                verify(manifest, {})

    def test_empty_archive(self):
        with tempfile.TemporaryDirectory() as root:
            manifest = archive({}, Path(root) / "empty")
            self.assertEqual(manifest["records"], 0)
            self.assertEqual(verify(manifest, {}), {})
