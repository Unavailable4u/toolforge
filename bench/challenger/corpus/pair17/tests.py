from tool import run


def test_totals_the_basket():
    assert run({"items": ["a", "b"], "prices": {"a": 2, "b": 5}}) == {"total": 7}


def test_repeated_items():
    assert run({"items": ["a", "a", "a"], "prices": {"a": 4}}) == {"total": 12}


def test_empty_basket():
    assert run({"items": [], "prices": {}}) == {"total": 0}
