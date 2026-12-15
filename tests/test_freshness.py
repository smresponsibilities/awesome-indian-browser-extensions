import unittest
import sys
from datetime import date
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from review_freshness import review
class FreshnessTests(unittest.TestCase):
    def test_threshold(self):
        e={"url":"https://example.org","verified_on":"2026-01-01"}
        self.assertEqual(review([e],date(2026,4,1)),[])
        self.assertEqual(len(review([e],date(2026,4,2))),1)
    def test_future(self):
        with self.assertRaises(ValueError):
            review([{"url":"https://example.org","verified_on":"2026-01-02"}],date(2026,1,1))
