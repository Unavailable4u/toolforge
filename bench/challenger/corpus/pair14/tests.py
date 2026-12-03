from tool import run


def test_all_passed():
    assert run({"results": [{"name": "a", "status": "pass"}]}) == {"ran": 1, "rate": 1.0}


def test_skipped_checks_do_not_count():
    results = [{"name": "a", "status": "fail"}, {"name": "b", "status": "skip"}]
    assert run({"results": results}) == {"ran": 1, "rate": 0.0}


def test_no_checks():
    assert run({"results": []}) == {"ran": 0, "rate": None}
