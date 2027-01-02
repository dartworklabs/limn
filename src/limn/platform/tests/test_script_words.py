"""The words that say something of a line of source, in any script (limn.platform.script_words).

Run: uv run pytest -q src/limn/platform/tests/test_script_words.py
"""

import unicodedata

import pytest

from limn.platform.script_words import script_pieces, script_words, words_say


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("Heat pumps move 3.50 of the heat", {"Heat", "pumps", "move", "3.50", "heat"}),
        ("열펌프는 열을 옮긴다", {"열펌프는", "열을", "옮긴다"}),
        ("données mesurées", {"données", "mesurées"}),
        ("тепло из дома", {"тепло", "дома"}),
        ("热泵把热", {"热泵", "泵把", "把热"}),
        ("ความร้อน", {"คว", "วา", "าม", "มร", "รอ", "อน"}),
        ("קִיר הַבִּנְיָן", {"קיר", "הבנין"}),
    ],
    ids=["English", "Korean", "French", "Russian", "Chinese", "Thai", "Hebrew with its vowels"],
)
def test_the_words_of_a_line(text, words):
    """Letters alone, whatever is written around them, and typed in one sign or in two."""
    assert script_words(text) == words
    assert script_words(unicodedata.normalize("NFD", text)) == words


def test_the_pieces_of_a_line_are_its_words_in_order_or_its_letters():
    """A short word counts here, and a sentence without spaces is as many pieces as it has letters."""
    assert script_pieces("in 3.5 of a дом") == ["in", "3.5", "of", "a", "дом"]
    assert script_pieces("热泵 2 台") == ["热", "泵", "2", "台"]


@pytest.mark.parametrize(
    ("latin", "unspaced"),
    [("reject artificial intelligence", "拒绝人工智能"), ("heat pumps", "ヒートポンプ"), ("", "")],
)
def test_a_sentence_without_spaces_says_about_what_its_translation_does(latin, unspaced):
    """Its letters stand in one pair fewer than there are, each half a word."""
    assert abs(words_say(script_words(latin)) - words_say(script_words(unspaced))) <= 1
