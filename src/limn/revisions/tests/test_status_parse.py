"""What the stored status of a finished comparison (status.json) is read as: a finished one, or none."""

import json
import unittest

from hypothesis import given, strategies as st

from limn.revisions.status_parse import FailedComparison, IdleComparison, ReadyComparison, parse_stored_status

READY = {"state": "ready", "engine": "xelatex", "warnings": ["w"], "error": None, "reason": None}
FAILED = {"state": "error", "engine": "pdflatex", "warnings": [], "error": "실패", "reason": "timeout"}


class StoredStatus(unittest.TestCase):
    """parse_stored_status, pure: the text of a status.json as a comparison."""

    def test_what_a_finished_job_stored_is_read(self):
        """A finished PDF keeps its warnings and engine, a failure its text and reason."""
        self.assertEqual(parse_stored_status(json.dumps(READY)), ReadyComparison(("w",), "xelatex"))
        self.assertEqual(parse_stored_status(json.dumps(FAILED)), FailedComparison("실패", "timeout"))

    def test_a_field_that_is_not_there_is_empty(self):
        """A status of nothing but its state is a finished comparison without warnings, text or reason."""
        self.assertEqual(parse_stored_status('{"state": "ready"}'), ReadyComparison((), "pdflatex"))
        self.assertEqual(parse_stored_status('{"state": "error"}'), FailedComparison(None, None))

    def test_an_engine_no_comparison_is_made_with_is_pdflatex(self):
        """A stored value that names no engine of a comparison is not passed on."""
        for stored in ("pdflatex", "lualatex", None, 3, ["xelatex"]):
            with self.subTest(stored=stored):
                found = parse_stored_status(json.dumps({**READY, "engine": stored}))
                self.assertEqual(found, ReadyComparison(("w",), "pdflatex"))

    def test_a_field_no_answer_can_hold_makes_it_no_comparison(self):
        """Warnings that are no list of texts, and a text or reason that is none or holds half a surrogate pair, came
        from no job of this server. The comparison is made again."""
        for row, field, values in (
            (READY, "warnings", (None, 3, "w", {"a": 1}, ["w", 3], ["\ud83d"], float("nan"))),
            (FAILED, "error", (3, ["a"], "\ud83d", float("nan"), True)),
            (FAILED, "reason", (3, ["timeout"], "\ud83d", float("nan"), {})),
        ):
            for value in values:
                with self.subTest(field=field, value=value):
                    self.assertEqual(parse_stored_status(json.dumps({**row, field: value})), IdleComparison())

    def test_what_is_no_finished_status_is_no_comparison(self):
        """Another state, another shape, and text that is no JSON - or more nested than json reads."""
        for text in ("", "bad", "[]", "null", "1", "{}", '{"state":"running"}', '{"state":["ready"]}', "[" * 30000):
            with self.subTest(text=text[:20]):
                self.assertEqual(parse_stored_status(text), IdleComparison())

    @given(
        st.fixed_dictionaries(
            {"state": st.sampled_from(["ready", "error"])},
            optional={
                name: st.recursive(
                    st.none() | st.booleans() | st.floats() | st.text(st.characters(exclude_categories=())),
                    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=3), inner, max_size=3),
                    max_leaves=5,
                )
                for name in ("engine", "warnings", "error", "reason", "more")
            },
        )
    )
    def test_whatever_is_read_can_be_answered(self, row: dict[str, object]):
        """Every text of the comparison read from any object can be sent as UTF-8."""
        match parse_stored_status(json.dumps(row)):
            case ReadyComparison(warnings=warnings):
                texts = warnings
            case FailedComparison(message=message, reason=reason):
                texts = (message or "", reason or "")
            case IdleComparison():
                texts = ()
        for text in texts:
            text.encode()
