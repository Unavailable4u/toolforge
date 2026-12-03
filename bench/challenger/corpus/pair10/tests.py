from tool import run


def test_minutes_and_seconds():
    assert run({"minutes": 2, "seconds": 5}) == {"total_seconds": 125}


def test_hours():
    assert run({"hours": 3}) == {"total_seconds": 10800}


def test_nothing_given():
    assert run({}) == {"total_seconds": 0}
