from tool import run


def test_counts_each_occurrence():
    assert run({"text": "abcabc", "term": "abc"}) == {"count": 2}


def test_occurrences_do_not_overlap():
    assert run({"text": "aaaa", "term": "aa"}) == {"count": 2}


def test_missing_term():
    assert run({"text": "hello", "term": "z"}) == {"count": 0}
