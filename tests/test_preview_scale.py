"""Synthetic scale and preview regressions; no network or catalog writes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from validate import load, validate
from generate import render, render_html


class PreviewScaleTests(unittest.TestCase):
    def setUp(self):
        self.config = load("config.json")

    def fixtures(self, n):
        return [
            {"id": f"fixture-{i}", "name": f"Synthetic {i:05}",
             "category": self.config["categories"][i % len(self.config["categories"])],
             "url": f"https://example.org/tool/{i}", "description": "Synthetic only.",
             "sources": ["https://example.org/evidence"],
             "verified_on": "2020-01-01", "status": "documented",
             "metadata": {k: "unknown" for k in self.config["metadata_fields"]}}
            for i in range(n)
        ]

    def test_scale_and_order(self):
        for n in (0, 1, 10, 50, 100, 500, 1000, 10000):
            with self.subTest(size=n):
                entries = self.fixtures(n)
                self.assertEqual(validate(entries, self.config), n)
                page = render_html(entries, self.config)
                self.assertEqual(page.count("<article>"), n)
                self.assertEqual(page, render_html(list(reversed(entries)), self.config))
                self.assertEqual(render(entries, self.config),
                                 render(list(reversed(entries)), self.config))

    def test_duplicate_at_scale(self):
        entries = self.fixtures(1000)
        entries[-1]["url"] = entries[0]["url"]
        with self.assertRaises(ValueError):
            validate(entries, self.config)

    def test_empty_and_no_script_contract(self):
        page = render_html([], self.config)
        self.assertIn('id="empty">No approved entries yet.', page)
        self.assertIn('aria-controls="catalog" disabled', page)
        self.assertIn("<noscript>", page)
        page = render_html(self.fixtures(1), self.config)
        self.assertIn('id="empty" hidden', page)
        self.assertIn(">1 entry</p>", page)
        self.assertIn("No matching entries.", page)
