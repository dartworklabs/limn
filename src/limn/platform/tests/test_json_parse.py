"""is_object and is_list (limn.platform.json_parse)."""

import json

from limn.platform.json_parse import is_list, is_object


def test_an_object_and_a_list_are_told_from_every_other_json_value() -> None:
    """is_object is true of {} and of nothing else, is_list of [] and of nothing else; both when they are empty too."""
    values = json.loads('[{}, {"a": 1}, [], [1], "", "x", 0, 1.5, true, false, null]')
    assert [is_object(v) for v in values] == [True, True] + [False] * 9
    assert [is_list(v) for v in values] == [False, False, True, True] + [False] * 7
