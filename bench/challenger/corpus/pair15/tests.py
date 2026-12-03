from tool import run


def test_counts_lines():
    assert run({"text": "a\nb\nc"})["lines"] == 3


def test_longest_line():
    assert run({"text": "a\nlonger line\nb"})["longest"] == 11


def test_empty_text():
    assert run({"text": ""}) == {"lines": 0, "longest": 0, "has_tabs": False}
