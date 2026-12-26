"""A pin's refresh checks the local pair against the actual publication, even on a quiet watch tick."""

import dataclasses
import json
from pathlib import Path

from limn.builds.document_store import cur_pages
from limn.builds.published_maps import FIGMAP_NAME
from limn.builds.values import BuildOk

from helpers import Base, minimal_pdf, ps, set_config
from helpers_figure import FigureRepo, fake_poppler, make_figure_set_docs
from helpers_files import rewrite_in_place


class FigurePublication(Base):
    """Exercise pin, sync and build wiring with a real publication and the test renderer."""

    def setUp(self):
        """Publish the first local pair without a remote or a periodic watch."""
        super().setUp()
        fake_poppler(self, Path(self.tmp.name))
        (self.src / "figs").mkdir()
        self.original = minimal_pdf("first")
        self.mapping = FigureRepo.render(self.src, self.original)
        (self.src / "reviewer.pdf").write_bytes(self.original)
        docs = make_figure_set_docs(self.src, ps.APP.C.paths)
        ps.APP.set_docs(docs)
        self.fig = docs[1]
        self.pdf = self.fig.main.parent / "figures.pdf"
        self.assertIsInstance(ps.APP.build_requests.init_doc(self.fig, no_build=True, wait=True), BuildOk)
        self.first = cur_pages(self.fig)

    def refresh(self):
        """Return exactly what a closing figure pin receives from the instance."""
        return ps.APP.pin_context().refresh_files({"doc": "fig"})

    def test_unchanged_publication_is_current_only_for_the_figure(self):
        """An idle tick can confirm a match without another import or a remote check."""
        self.assertEqual(self.refresh(), "current")
        self.assertEqual(cur_pages(self.fig), self.first)
        self.assertIsNone(ps.APP.pin_context().refresh_files({"doc": "ms"}))
        self.assertIsNone(ps.APP.pin_context().refresh_files({"doc": "rv"}))
        view = ps.APP.docs[2]
        self.assertEqual((cur_pages(view) / view.pdf_name).read_bytes(), self.original)

    def test_pending_until_both_files_arrive_even_after_the_watch_settles(self):
        """Settling a mismatch must not hide it on a second close or replace the last good publication."""
        second = minimal_pdf("second")
        self.pdf.write_bytes(second)
        self.assertEqual(self.refresh(), "pending")
        self.assertEqual(self.refresh(), "pending")
        self.assertEqual((cur_pages(self.fig) / self.fig.pdf_name).read_bytes(), self.original)
        FigureRepo.render(self.src, second)
        self.assertEqual(self.refresh(), "current")
        self.assertEqual((cur_pages(self.fig) / self.fig.pdf_name).read_bytes(), second)

    def test_pdf_overwritten_in_the_same_tick_is_pending(self):
        """A producer can replace the PDF bytes without changing the watch signature."""
        rewrite_in_place(self.pdf, minimal_pdf("other"))
        self.assertEqual(self.refresh(), "pending")
        self.assertEqual(cur_pages(self.fig), self.first)

    def test_map_alone_can_leave_the_local_pair_unpublished(self):
        """A rollback to a published map for the same PDF invalidates the match."""
        self.mapping["pages"][0]["title"] = "Revised"
        self.fig.main.write_text(json.dumps(self.mapping), encoding="utf-8")
        self.assertEqual(self.refresh(), "current")
        self.assertEqual((cur_pages(self.fig) / FIGMAP_NAME).read_bytes(), self.fig.main.read_bytes())
        (self.fig.dir / "pages.cur").write_text(self.first.name, encoding="utf-8")
        self.assertEqual(self.refresh(), "pending")

    def test_missing_publication_copy_cannot_be_certified_by_the_history(self):
        """A previously successful import is insufficient when the published map is gone."""
        (self.first / FIGMAP_NAME).rename(self.first / "old-map.json")
        self.assertEqual(self.refresh(), "pending")

    def test_invalid_map_reports_unknown_and_preserves_the_last_good_build(self):
        """An unreadable pair has no trustworthy publication answer."""
        self.fig.main.write_text("{}", encoding="utf-8")
        self.assertEqual(self.refresh(), "unknown")
        self.assertEqual(cur_pages(self.fig), self.first)

    def test_failed_render_reports_unknown_and_preserves_the_last_good_build(self):
        """Finishing a background import does not establish that it succeeded."""
        (Path(self.tmp.name) / "poppler" / "pdftoppm").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        FigureRepo.render(self.src, minimal_pdf("second"))
        self.assertEqual(self.refresh(), "unknown")
        self.assertEqual(cur_pages(self.fig), self.first)

    def test_unavailable_pull_does_not_certify_an_older_matching_pair(self):
        """The configured pull cannot run outside a checkout, even though the local pair matches."""
        set_config(git_pull=True)
        self.assertEqual(self.refresh(), "unknown")

    def test_expired_budget_cannot_certify_a_matching_pair(self):
        """An in-flight build outlasting the shared budget prevents verification."""
        sync = ps.APP.sync_service
        context = dataclasses.replace(sync.context(), refresh_budget=0.01)
        sync.context = lambda: context
        with self.fig.lock:
            self.assertEqual(self.refresh(), "unknown")
