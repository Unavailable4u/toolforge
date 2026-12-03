from tool import run


def test_first_page():
    assert run({"items": ["a", "b", "c"], "page": 1, "page_size": 2}) == {
        "items": ["a", "b"],
        "total_pages": 2,
    }


def test_last_page_is_partial():
    assert run({"items": ["a", "b", "c"], "page": 2, "page_size": 2})["items"] == ["c"]


def test_page_past_the_end_is_empty():
    assert run({"items": ["a", "b", "c", "d", "e"], "page": 9, "page_size": 2}) == {
        "items": [],
        "total_pages": 3,
    }
