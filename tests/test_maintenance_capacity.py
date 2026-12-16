import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from maintenance_publish import ledger_capacity, observation_id, MAX_LEDGER_RECORDS


def ledger(n):
    result = {}
    for i in range(n):
        row = {"type": "review", "subject": f"example/{i}",
               "observation": i, "decision": "requires-human-review"}
        result[observation_id(row)] = row
    return result


class CapacityTests(unittest.TestCase):
    def test_warning_threshold(self):
        self.assertFalse(ledger_capacity(ledger(3999))["warning"])
        self.assertTrue(ledger_capacity(ledger(4000))["warning"])

    def test_empty_ledger(self):
        result = ledger_capacity({})
        self.assertEqual(result["records"], 0)
        self.assertFalse(result["warning"])
        self.assertGreater(result["bytes"], 0)
