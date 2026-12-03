from tool import run


def test_whole_kibibytes():
    assert run({"bytes": 4096})["kib"] == 4.0


def test_half_a_kibibyte():
    assert run({"bytes": 1536})["kib"] == 1.5


def test_nothing():
    assert run({"bytes": 0}) == {"kib": 0.0, "mib": 0.0}
