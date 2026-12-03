from tool import run


def test_long_text_is_cut():
    assert run({"text": "abcdefgh", "limit": 3}) == {"text": "abc", "truncated": True}


def test_short_text_is_kept():
    assert run({"text": "abc", "limit": 10}) == {"text": "abc", "truncated": False}


def test_limit_zero_removes_everything():
    assert run({"text": "abc", "limit": 0}) == {"text": "", "truncated": True}
