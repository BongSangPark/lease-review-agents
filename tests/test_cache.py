import pytest

from agents.cache import Cache

ARTICLES = {"민법 제1조": {"id": "민법 제1조", "title": "기간", "text": "기간은 2년으로 본다. 임차인에게 불리한 약정은 효력이 없다."}}
CLAUSE = {"id": "c1", "label": "1", "text": "임대차 기간은 1년으로 한다."}
OTHER = {"id": "c2", "label": "2", "text": "행복빌라 301호의 보증금은 3억원으로 한다."}
DRAFT = {"clause_id": "c1", "verdict": "위법", "reason": "기간을 1년으로 정했지만 2년으로 봅니다.",
         "citations": ["민법 제1조"], "suggestion": "임대차 기간은 2년으로 한다."}


def put(cache, clause=CLAUSE, **change):
    cache.put(clause, {**DRAFT, **change}, ["민법 제1조"], [clause, OTHER], ARTICLES)


def test_same_text_is_found_whatever_the_spacing():
    cache = Cache()
    put(cache)
    assert cache.get("임대차  기간은\n1년으로 한다. ") == {"draft": DRAFT, "evidence": ["민법 제1조"]}
    assert cache.get("임대차 기간은 3년으로 한다.") is None


def test_forgets_after_a_day_and_does_not_extend():
    now = [0.0]
    cache = Cache(clock=lambda: now[0])
    put(cache)
    now[0] = 86399
    assert cache.get(CLAUSE["text"])
    now[0] = 86400
    assert cache.get(CLAUSE["text"]) is None and len(cache) == 0


def test_drops_the_oldest_when_full():
    cache = Cache(limit=2)
    for text in ("가", "나", "다"):
        put(cache, {**CLAUSE, "text": text}, reason="", suggestion="")
    assert [bool(cache.get(t)) for t in ("가", "나", "다")] == [False, True, True]


@pytest.mark.parametrize("text", [
    "전항의 금액은 계약일에 지급한다.", "제3조에 따라 수리비를 부담한다.", "제 2 항을 어기면 해지한다.",
    "위 금액을 말일에 낸다.", "위의 주택을 인도한다.", "본조의 의무를 진다.", "상기 주택을 인도한다.",
    "별지 목록의 시설을 복구한다.", "아래 계좌로 지급한다.", "해당 금액을 공제한다.", "앞 조항을 준용한다.", "전항에서 정한 날에 낸다.", "3조의 기간을 따른다.",
])
def test_clause_that_leans_on_another_is_never_kept(text):
    cache = Cache()
    put(cache, {**CLAUSE, "text": text}, reason="적정합니다.", suggestion="")
    assert len(cache) == 0


@pytest.mark.parametrize("text", [
    "임차인은 계약을 위반하면 책임을 진다.", "임차인은 수리를 위하여 협조한다.", "불법 행위 시 해지한다.", "101동 301호를 인도한다."])
def test_ordinary_words_are_not_taken_for_a_reference(text):
    cache = Cache()
    put(cache, {**CLAUSE, "text": text}, reason="", suggestion="")
    assert len(cache) == 1


@pytest.mark.parametrize("change", [
    {"reason": "보증금 3억원에 비해 짧습니다."}, {"suggestion": "301호의 기간은 2년으로 한다."},
    {"reason": "행복빌라의 기간은 2년입니다."},
])
def test_result_that_mentions_another_clause_is_never_kept(change):
    cache = Cache()
    put(cache, **change)
    assert len(cache) == 0


def test_text_itself_is_not_kept():
    cache = Cache()
    put(cache, {**CLAUSE, "text": "임차인 홍길동은 1년간 산다."})
    assert len(cache) == 1 and "홍길동" not in repr(vars(cache))
