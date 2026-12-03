from tool import run


def test_letters():
    assert run({"scores": [91, 85, 73, 64, 12]})["grades"] == ["A", "B", "C", "D", "F"]


def test_passing_count():
    assert run({"scores": [99, 65, 30]})["passed"] == 2


def test_no_scores():
    assert run({"scores": []}) == {"grades": [], "passed": 0}
