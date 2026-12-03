from tool import run


def test_two_decimals_by_default():
    assert run({"amounts": [1, 2]}) == {"total": "3.00"}


def test_cents_add_up():
    assert run({"amounts": [0.1, 0.2]}) == {"total": "0.30"}


def test_empty_list():
    assert run({"amounts": []}) == {"total": "0.00"}
