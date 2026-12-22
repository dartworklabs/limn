"""Drag over a real Typst publication, propose an edit and reopen the saved pin."""

import shutil
import unittest
from urllib.parse import urlparse

from limn.builds.values import BuildOk
from limn.runtime.documents import Doc

from helpers import ps
from helpers_browser import BrowserBase


@unittest.skipUnless(
    all(shutil.which(tool) for tool in ("limn-typst", "pdftotext", "pdftoppm", "pdfinfo")),
    "needs limn-typst and Poppler",
)
class TypstBrowser(BrowserBase):
    """Use the server's actual pick handler, including the map from the compiler."""

    def route(self, route):
        """Forward this manuscript's drag instead of using the fixture's LaTeX answer."""
        if urlparse(route.request.url).path == "/api/pick":
            return self.forward(route)
        return super().route(route)

    def test_propose_on_included_line(self):
        """A drag at the start of the first printed row selects an included line and pre-fills the suggestion."""
        from playwright.sync_api import expect

        src = self.main.parent
        main = src / "paper.typ"
        main.write_text('#set page(width: 400pt, height: 500pt, margin: 40pt)\n#include "part.typ"')
        part = src / "part.typ"
        part.write_text("// section\nThe measured temperature.")
        doc = Doc("paper", "Typst", "typst", src, main, paths=ps.APP.C.paths)
        ps.APP.set_docs([doc])
        self.addCleanup(ps.APP.set_docs, None)
        self.assertIsInstance(ps.APP.build_requests.build_all(doc), BuildOk)
        page = self.open(0, lang="en")
        box = page.locator("#p1").bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.1, box["y"] + box["height"] * 0.08)
        with page.expect_response(lambda r: urlparse(r.url).path == "/api/pick") as picked:
            page.mouse.down()
            page.mouse.move(box["x"] + box["width"] * 0.3, box["y"] + box["height"] * 0.105, steps=6)
            page.mouse.up()
        result = picked.value.json()
        self.assertEqual((result["via"], result["file"], result["lo"], result["hi"]), ("typst", str(part), 2, 2))
        page.locator("#sel-pop textarea").fill("Specify the sensor.")
        page.locator("#sel-pop [data-act=pop-more]").click()  # the suggestion is in the panel, with the note kept
        expect(page.locator("#note")).to_have_value("Specify the sensor.")
        page.locator("#c-sg-tg").click()
        proposal = page.locator("#c-sg-text")
        expect(proposal).to_have_value("The measured temperature.")
        proposal.fill("The indoor temperature.")
        with page.expect_response(lambda r: urlparse(r.url).path == "/api/pin") as saved:
            page.locator("#btn-save").click()
        self.assertEqual(saved.value.status, 200)
        page.reload()
        page.get_by_text("Specify the sensor.", exact=True).first.wait_for()
        self.assertIn("indoor", page.locator("body").inner_text())
