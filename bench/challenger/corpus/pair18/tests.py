from tool import run


def test_keeps_every_item():
    assert sorted(run({"items": ["c", "a", "b"], "seed": 1})["order"]) == ["a", "b", "c"]


def test_single_item():
    assert run({"items": ["x"], "seed": 9}) == {"order": ["x"]}


def test_empty_list():
    assert run({"items": [], "seed": 0}) == {"order": []}
