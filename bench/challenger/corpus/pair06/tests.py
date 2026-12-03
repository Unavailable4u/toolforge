from tool import run


def test_odd_order():
    assert run({"numbers": [9, 1, 5]}) == {"median": 5, "count": 3}


def test_repeated_values():
    assert run({"numbers": [2, 2, 8]}) == {"median": 2, "count": 3}


def test_negative_values():
    assert run({"numbers": [-4, -9, -1]})["median"] == -4
