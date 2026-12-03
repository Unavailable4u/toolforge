from tool import run


def test_maximum():
    assert run({"numbers": [1, 7, 3]}) == {"count": 3, "max": 7}


def test_negative_numbers():
    assert run({"numbers": [-5, -2]})["max"] == -2


def test_empty_list_has_no_items():
    assert run({"numbers": []})["count"] == 0
