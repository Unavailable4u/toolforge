from tool import run


def test_two_words():
    assert run({"name": "grace hopper"}) == {"initials": "GH"}


def test_punctuation_separates_words():
    assert run({"name": "jean-luc picard"}) == {"initials": "JLP"}


def test_empty_name():
    assert run({"name": ""}) == {"initials": ""}
