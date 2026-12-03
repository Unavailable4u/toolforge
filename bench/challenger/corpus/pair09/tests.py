from tool import run


def test_averages_numbers():
    assert run({"readings": "1;2;6"}) == {"count": 3, "mean": 3.0}


def test_missing_readings_are_not_counted():
    assert run({"readings": "n/a;5"}) == {"count": 1, "mean": 5.0}


def test_empty_string():
    assert run({"readings": ""}) == {"count": 0, "mean": None}
