"""A pin follows its text through an edit in any script (limn.pins.location.anchor_resync, by the words of
limn.platform.script_words).

Run: uv run pytest -q src/limn/pins/location/tests/test_followed_scripts.py
"""

import pytest

from limn.pins.location.anchor_resync import resync
from limn.pins.location.likeness import Likeness
from limn.pins.location.line_anchors import anchor_of
from limn.pins.location.line_diff import Previous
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
    ("pinned", "another"),
    [
        ("우리는 人工知能技術을 거부한다.", "저자는 人工知能技術을 채택한다."),
        ("We reject 人工知能技術研究 completely.", "They adopt 人工知能技術研究 today."),
    ],
    ids=["Korean", "English"],
)
def test_a_name_in_chinese_letters_does_not_make_two_sentences_one(pinned, another):
    """The name stands in as many pairs of letters as it has letters, and says no more than one written in the letters of
    the sentence."""
    assert followed(["First.", "", pinned, "", "End."], ["First.", "", another, "", "End."], 3, seen=True) is None


@pytest.mark.parametrize("script", SENTENCES)
def test_two_sentences_of_one_alphabet_are_not_half_alike(script):
    """Those of a script without spaces hold much the same letters."""
    pinned, reworded, *others = SENTENCES[script]
    likeness = Likeness([pinned], {0}, dict(enumerate([reworded, *others])))
    assert [likeness.half(0, j) for j in range(3)] == [True, False, False]
