from tool import run


def test_found():
    assert run({"items": ["x", "y", "z"], "target": "z"}) == {"found": True, "index": 2}


def test_first_of_several():
    assert run({"items": ["q", "q"], "target": "q"})["index"] == 0


def test_not_found():
    assert run({"items": ["x"], "target": "y"})["found"] is False
