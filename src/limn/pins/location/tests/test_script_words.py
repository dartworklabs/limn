"""What two versions of a line are compared by in any script (limn.pins.location.script_words), and that a pin follows its
text in each of them through an edit.

Run: uv run pytest -q src/limn/pins/location/tests/test_script_words.py
"""

import unicodedata

import pytest

from limn.pins.location.anchor_resync import resync
from limn.pins.location.line_anchors import anchor_of
from limn.pins.location.line_diff import Previous
from limn.pins.location.script_words import script_pieces, script_words
from limn.pins.location.tex_lines import norm
from limn.pins.model import OpenPin

# A sentence of a script, the same with one to three words exchanged, and two others.
SENTENCES = {
    "Hindi": (
        "ठंडे स्रोत से ऊष्मा पंप गर्मी को इमारत तक पहुँचाता है और बिजली कम खर्च करता है।",
        "ठंडे स्रोत से ऊष्मा पंप ऊर्जा को मकान तक पहुँचाता है और बिजली कम उपयोग करता है।",
        "प्रयोगशाला में मापे गए परिणाम पिछले वर्ष के अध्ययन से बहुत अलग निकले।",
        "खिड़की की सतह का तापमान सर्दियों में लगातार गिरता रहा।",
    ),
    "Thai": (
        "ปั๊มความร้อนนำพลังงานจากแหล่งเย็นไปยังอาคารและใช้ไฟฟ้าน้อยลง",
        "ปั๊มความร้อนนำพลังงานจากแหล่งเย็นเข้าสู่บ้านและใช้เชื้อเพลิงน้อยลง",
        "ผลการวัดในห้องปฏิบัติการแตกต่างจากการศึกษาเมื่อปีที่แล้วมาก",
        "อุณหภูมิผิวหน้าต่างลดลงอย่างต่อเนื่องในฤดูหนาว",
    ),
    "Japanese": (
        "ヒートポンプは低温の熱源から建物へ熱を運び、消費電力を減らす。",
        "ヒートポンプは低温の熱源から住宅へ熱を運び、消費電力を減らす。",
        "実験室で測定した結果は昨年の研究とは大きく異なっていた。",
        "窓の表面温度は冬の間ずっと下がり続けた。",
    ),
    "Arabic": (
        "تنقل المضخة الحرارية الطاقة من مصدر بارد إلى المبنى وتقلل استهلاك الكهرباء.",
        "تنقل المضخة الحرارية الطاقة من مصدر بارد إلى المنزل وتقلل استهلاك الكهرباء.",
        "اختلفت نتائج المختبر كثيرا عن دراسة العام الماضي.",
        "انخفضت حرارة سطح النافذة طوال فصل الشتاء.",
    ),
    "Russian": (
        "Насосы переносят тепло из холодного источника в здание и экономят энергию.",
        "Насосы переносят тепло из холодного источника в дом и экономят энергию.",
        "Результаты лаборатории сильно отличались от прошлогоднего исследования.",
        "Температура поверхности окна всю зиму продолжала падать.",
    ),
}


def followed(old: list[str], new: list[str], line: int, *, seen: bool) -> int | None:
    """Where the pin on that line of old (from 1) is in new, None when it is lost. seen: the server saw old; otherwise it
    was started since, and has the pin's anchor alone."""
    pin = OpenPin.from_record(
        {
            "id": 1,
            "file": "main.tex",
            "lo": line,
            "hi": line,
            "anchor": anchor_of(old, line, line),
            "synced_at": 1,
            "status": "open",
            "rev": 1,
        }
    )
    copy = Previous(old, new) if seen else None
    now = resync(pin, pin.core.place, new, [norm(text) for text in new], 2, "main.tex", copy)
    assert now is not None
    return None if now.record.get("stale") else now.core.place.lo


@pytest.mark.parametrize("script", SENTENCES)
def test_a_pin_follows_its_sentence_past_a_paragraph_that_arrived_above(script):
    """A server that was started since finds the sentence, which stands as it was, by its own words."""
    pinned, _, first, other = SENTENCES[script]
    assert followed([first, "", pinned], [first, "", other, "", pinned], 3, seen=False) == 5


@pytest.mark.parametrize("script", SENTENCES)
def test_a_pin_follows_its_sentence_when_words_of_it_are_exchanged(script):
    """Most of its words stay, and a paragraph arrived before it in the same save."""
    pinned, reworded, first, other = SENTENCES[script]
    assert followed([first, "", pinned, "", "End."], [first, "", other, "", reworded, "", "End."], 3, seen=True) == 5


@pytest.mark.parametrize("script", SENTENCES)
def test_a_pin_whose_sentence_gave_way_to_another_is_lost(script):
    """Another sentence of the same script says other words."""
    pinned, _, first, other = SENTENCES[script]
    assert followed([first, "", pinned, "", "End."], [first, "", other, "", "End."], 3, seen=True) is None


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
