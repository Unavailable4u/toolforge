from tool import run


def test_most_frequent_comes_first():
    assert run({"tags": ["x", "y", "y"]}) == {"ranking": ["y", "x"], "counts": [2, 1]}


def test_three_different_frequencies():
    assert run({"tags": ["a", "b", "c", "c", "b", "c"]})["ranking"] == ["c", "b", "a"]


def test_no_tags():
    assert run({"tags": []}) == {"ranking": [], "counts": []}
