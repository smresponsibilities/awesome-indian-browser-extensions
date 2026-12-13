"""Offline browser regression of actual generated synthetic catalogs.

Run: python scripts/browser_smoke.py
Requires Playwright and an existing Chrome/Chromium; no browser download.
Artifacts contain synthetic fixtures only. No catalog files are modified.
"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from generate import render_html
from validate import load

CONFIG = load("config.json")
OUTPUT = Path(os.environ.get("BROWSER_ARTIFACTS", tempfile.mkdtemp(prefix="catalog-browser-")))


def fixtures(size):
    result = []
    for i in range(size):
        metadata = {k: "unknown" for k in CONFIG["metadata_fields"]}
        if CONFIG["kind"] == "resumes":
            metadata["consent"] = "explicit-opt-in"
        result.append({
            "id": f"fixture-{i}", "name": f"Synthetic tool {i:05}",
            "category": CONFIG["categories"][i % len(CONFIG["categories"])],
            "description": ("नमस्ते café " + "longword" * 80) if i == 0 else "Synthetic only.",
            "url": f"https://example.org/tool/{i}",
            "sources": ["https://example.org/evidence"],
            "verified_on": "2020-01-01", "status": "documented",
            "metadata": metadata,
        })
    return result


class BrowserSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        OUTPUT.mkdir(parents=True, exist_ok=True)
        path = os.environ.get("CHROME_BIN") or next(
            (p for name in ("chromium", "google-chrome", "chromium-browser")
             if (p := shutil.which(name))), None)
        if not path:
            raise RuntimeError("Existing Chromium/Chrome required; set CHROME_BIN")
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        cls.browser = cls.pw.chromium.launch(executable_path=path, headless=True)
        cls.addClassCleanup(cls.browser.close)
        print("Browser:", cls.browser.version, "Artifacts:", OUTPUT, flush=True)

    def page(self, width=390, height=844, js=True):
        context = self.browser.new_context(
            viewport={"width": width, "height": height},
            java_script_enabled=js, service_workers="block")
        self.addCleanup(context.close)
        context.route("**/*", lambda route: route.abort())
        page = context.new_page()
        page.set_default_timeout(5000)
        return page

    def load_page(self, page, html):
        page.set_content(html, wait_until="load")
        self.assertEqual(page.locator('meta[name="robots"]').get_attribute("content"), "noindex")
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))

    def test_empty_desktop_and_mobile(self):
        for width, height in ((1440, 900), (390, 844)):
            with self.subTest(width=width):
                page = self.page(width, height)
                self.load_page(page, render_html([], CONFIG))
                expect(page.get_by_role("searchbox")).to_be_disabled()
                expect(page.locator("#empty")).to_have_text("No approved entries yet.")
                expect(page.locator("#count")).to_have_text("0 entries")
                page.screenshot(path=OUTPUT / f"empty-{width}.png")

    def assert_filter(self, page, size):
        search = page.get_by_role("searchbox", name="Filter catalog")
        expect(search).to_be_enabled()
        page.keyboard.press("Tab")
        expect(search).to_be_focused()
        self.assertNotEqual(search.evaluate("(e) => getComputedStyle(e).outlineStyle"), "none")
        search.fill("  नमस्ते  ")
        expect(page.locator("#count")).to_have_text("1 entry", timeout=1500)
        expect(page.locator("article:visible")).to_have_count(1)
        search.fill("no-such-synthetic-result")
        expect(page.locator("#count")).to_have_text("0 entries")
        expect(page.locator("#empty")).to_have_text("No matching entries.")
        expect(page.locator("#empty")).to_be_visible()
        search.fill("")
        expect(page.locator("#count")).to_have_text(f"{size} " + ("entry" if size == 1 else "entries"))
        expect(page.locator("#empty")).to_be_hidden()
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))

    def test_generated_populated_catalogs(self):
        for size in (1, 50, 1000):
            with self.subTest(size=size):
                page = self.page()
                self.load_page(page, render_html(fixtures(size), CONFIG))
                self.assert_filter(page, size)
                if size == 1:
                    page.screenshot(path=OUTPUT / "populated-mobile.png")

    def test_devanagari_platform_font(self):
        # Use actual generated HTML and isolate Hindi from Latin text so
        # Chromium reports the font that really supplied the rendered glyphs.
        entries = fixtures(1)
        entries[0]["description"] = "नमस्ते"
        page = self.page()
        self.load_page(page, render_html(entries, CONFIG))
        target = page.locator("article p").filter(has_text="नमस्ते")
        expect(target).to_have_text("नमस्ते")
        expect(target).to_be_visible()
        page.evaluate("document.fonts.ready")
        session = page.context.new_cdp_session(page)
        self.addCleanup(session.detach)
        session.send("DOM.enable")
        session.send("CSS.enable")
        root = session.send("DOM.getDocument")["root"]["nodeId"]
        node = session.send("DOM.querySelector", {
            "nodeId": root, "selector": "article p:nth-of-type(2)"
        })["nodeId"]
        self.assertGreater(node, 0)
        fonts = session.send("CSS.getPlatformFontsForNode", {"nodeId": node})["fonts"]
        print("Devanagari platform fonts:", fonts, flush=True)
        target.screenshot(path=OUTPUT / "devanagari-glyphs.png")
        self.assertTrue(any("Devanagari" in font["familyName"]
                            and font["glyphCount"] > 0 for font in fonts),
                        f"No Devanagari font supplying actual glyphs: {fonts}")

    def test_no_javascript(self):
        page = self.page(js=False)
        # A navigation creates the document with scripting disabled.
        # set_content uses document.write, which may parse noscript as raw text.
        # Fulfill exactly this synthetic URL locally; all other requests are blocked.
        html = render_html(fixtures(1), CONFIG)
        origin = "https://catalog.invalid/"
        page.route(origin, lambda route: route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html))
        page.goto(origin, wait_until="load")
        expect(page.get_by_role("searchbox")).to_be_disabled()
        # Playwright text matching deliberately skips NOSCRIPT elements.
        fallback = page.locator("noscript > p")
        expect(fallback).to_be_visible()
        self.assertEqual(fallback.inner_text(), "Filtering requires JavaScript. All approved entries remain available below.")
        expect(page.locator("article")).to_be_visible()
        expect(page.get_by_role("link", name="Synthetic tool 00000")).to_be_visible()
        page.screenshot(path=OUTPUT / "no-javascript.png")

    def test_mutant_filter_is_rejected(self):
        html = render_html(fixtures(50), CONFIG)
        old = "const hidden=!text.includes(query)"
        self.assertIn(old, html)
        page = self.page()
        self.load_page(page, html.replace(old, "const hidden=false", 1))
        search = page.get_by_role("searchbox", name="Filter catalog")
        expect(search).to_be_enabled()
        expect(page.locator("#count")).to_have_text("50 entries")
        search.fill("  नमस्ते  ")
        with self.assertRaises(AssertionError):
            expect(page.locator("#count")).to_have_text("1 entry", timeout=500)
        expect(page.locator("#count")).to_have_text("50 entries")

    def test_mutant_empty_is_rejected(self):
        html = render_html([], CONFIG)
        self.assertIn("No approved entries yet.", html)
        page = self.page()
        self.load_page(page, html.replace("No approved entries yet.", "Broken empty message"))
        with self.assertRaises(AssertionError):
            expect(page.locator("#empty")).to_have_text("No approved entries yet.", timeout=500)


if __name__ == "__main__":
    unittest.main(verbosity=2)
