from agents.config import DATA
from agents.retrieval import ALWAYS, LawIndex, load_articles, expand, rrf_fuse, tokens

ARTICLES = load_articles(DATA / "laws")


def test_every_expected_article_in_the_answer_key_exists():
    import json
    ids = {a["id"] for a in ARTICLES}
    samples = json.loads((DATA / "samples" / "samples.json").read_text(encoding="utf-8"))
    expected = {i for s in samples for c in s["clauses"] for i in c["articles"]}
    assert expected <= ids and set(ALWAYS) <= ids


def test_articles_are_split_one_by_one():
    assert len(ARTICLES) == 64
    by_id = {a["id"]: a for a in ARTICLES}
    assert "2기의 차임액" in by_id["민법 제640조"]["text"]
    assert "제641조" not in by_id["민법 제640조"]["text"]
    assert by_id["주택임대차보호법 제3조의4"]["title"].startswith("「민법」")


def test_rrf_prefers_items_ranked_by_both():
    assert rrf_fuse([[1, 2, 3], [2, 4, 1]])[0] == 2


def test_tokens_overlap_two_letters():
    assert tokens("전입신고 60") == ["전입", "입신", "신고", "60"]


def test_search_finds_article_by_keyword_and_never_repeats_always_articles():
    # 임베딩은 모두 같은 값이라 순서에 영향을 주지 않는다
    index = LawIndex(ARTICLES, [[1.0, 0.0]] * len(ARTICLES), lambda texts: [[1.0, 0.0]] * len(texts))
    (found,) = index.search(["임차인의 부속물매수청구권"])
    assert len(found) == 4 and not set(found) & set(ALWAYS)
    assert "민법 제646조" in found


def test_empty_query_list_skips_embedding():
    def fail(_):
        raise AssertionError
    assert LawIndex(ARTICLES, [[1.0]] * len(ARTICLES), fail).search([]) == []


def test_everyday_words_gain_legal_terms_once():
    assert expand("월세를 올린다") == "월세를 올린다 차임 증액"
    assert expand("차임을 지급한다") == "차임을 지급한다"
