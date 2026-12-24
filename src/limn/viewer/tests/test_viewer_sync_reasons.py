"""The words of a main sync that did not happen (documents/view-meta.ts SYNC_REASON): the status line, the sync badge
and [이유] say why in the reader's language. The server names the reason with a code word (limn.sync.rules), and a code
word that the table lacks would stand on the screen as it is, so the table is held against every reason that the server
gives.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_sync_reasons.py
"""

import json
import typing
import unittest

from limn.sync import rules

from helpers import extract_js_fn, js_const, js_i18n, run_node
from helpers_notices import node_or_skip

# Every reason that a sync status can carry: why a pull stopped or failed, and the reasons of the statuses that no pull
# answers.
REASONS = [
    *typing.get_args(rules.SkipReason),
    *typing.get_args(rules.FailReason),
    rules.deferred("")["reason"],
    rules.unexpected("")["reason"],
    "build_failed",
]


class SyncReasonWords(unittest.TestCase):
    """Why main sync is blocked is said in words, in Korean and in English."""

    def said(self, lang: str) -> dict[str, str]:
        """What [이유] of a blocked sync says (syncWhyText) for each reason of REASONS, in lang."""
        node_or_skip(self)
        js = [js_i18n(lang), js_const("SYNC_REASON"), extract_js_fn("tableEntry"), extract_js_fn("syncWhyText")]
        js.append(
            "console.log(JSON.stringify(Object.fromEntries(%s.map(reason=>"
            "[reason,syncWhyText({state:'blocked',reason})]))));" % json.dumps(REASONS)
        )
        return json.loads(run_node("\n".join(js)))

    def test_every_reason_of_the_server_is_said_in_words(self):
        """No reason reaches the reader as the server's code word, and no two reasons read the same."""
        for lang in ("ko", "en"):
            said = self.said(lang)
            for reason, text in said.items():
                with self.subTest(lang=lang, reason=reason):
                    self.assertNotIn(" — %s · " % reason, text)
                    if lang == "en":
                        self.assertFalse(any("가" <= c <= "힣" for c in text), text)
            self.assertEqual(len(set(said.values())), len(REASONS), said)


if __name__ == "__main__":
    unittest.main()
