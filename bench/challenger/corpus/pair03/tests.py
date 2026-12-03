from tool import run


def test_adds_the_numbers():
    assert run({"text": "4,5, 6"}) == {"sum": 15, "count": 3}


def test_blank_entries_are_ignored():
    assert run({"text": "1,,2,"}) == {"sum": 3, "count": 2}


def test_empty_text_is_zero():
    assert run({"text": ""}) == {"sum": 0, "count": 0}
