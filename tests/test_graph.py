import pytest

from agents.cache import Cache
from agents.graph import build_graph, check_citations, stream_events
from agents.models import ModelError
from agents.retrieval import ALWAYS

GOOD = {"verdict_correct": True, "grounded": True, "citations_relevant": True,
        "needs_more_evidence": False, "search_query": "", "feedback": "확인"}
BAD = {**GOOD, "verdict_correct": False, "feedback": "판정이 조문과 다릅니다."}
MORE = {**GOOD, "needs_more_evidence": True, "search_query": "차임 증액 한도", "feedback": "근거 부족"}


class Index:
    def __init__(self):
        self.articles = {i: {"id": i, "title": "", "text": i} for i in ("민법 제1조", "민법 제2조", *ALWAYS)}
        self.calls = []

    def search(self, queries):
        self.calls.append(queries)
        return [["민법 제1조"] if len(self.calls) == 1 else ["민법 제2조"] for _ in queries]


class Reviewer:
    def __init__(self, citations=("민법 제1조",), reason=""):
        self.calls, self.citations, self.reason = [], list(citations), reason

    def __call__(self, tasks, articles):
        self.calls.append(tasks)
        n = len(self.calls)
        return {t["id"]: {"clause_id": t["id"], "verdict": "위법", "reason": self.reason or f"{n}회차",
                          "citations": self.citations, "suggestion": ""} for t in tasks}, [{"model": "o"}]


class Evaluator:
    """조항별로 회차마다 돌려줄 평가를 지정한다."""

    def __init__(self, **plan):
        self.plan, self.calls = plan, []

    def __call__(self, tasks, articles):
        self.calls.append([t["id"] for t in tasks])
        return {t["id"]: self.plan[t["id"]].pop(0) for t in tasks}, [{"model": "c"}]


TWO = "1. 첫째 조건\n2. 둘째 조건"


def run(reviewer, evaluator, text=TWO):
    index = Index()
    return build_graph(index, reviewer, evaluator).invoke({"contract": text}), index


def test_all_pass_first_time():
    reviewer = Reviewer()
    state, index = run(reviewer, Evaluator(c1=[GOOD], c2=[GOOD]))
    assert [r["verdict"] for r in state["report"]] == ["위법", "위법"]
    assert len(reviewer.calls) == 1 and len(index.calls) == 1
    assert len(state["usage"]) == 2


def test_failed_clause_is_rewritten_and_passed_clause_is_untouched():
    reviewer, evaluator = Reviewer(), Evaluator(c1=[GOOD], c2=[BAD, GOOD])
    state, index = run(reviewer, evaluator)
    assert [r["reason"] for r in state["report"]] == ["1회차", "2회차"]
    assert [t["id"] for t in reviewer.calls[1]] == ["c2"]
    assert reviewer.calls[1][0]["feedback"] == BAD["feedback"]
    assert evaluator.calls == [["c1", "c2"], ["c2"]]
    assert len(index.calls) == 1


def test_missing_evidence_searches_again_only_for_that_clause():
    reviewer = Reviewer()
    state, index = run(reviewer, Evaluator(c1=[MORE, GOOD], c2=[BAD, GOOD]))
    assert index.calls[1] == ["차임 증액 한도"]
    second = {t["id"]: t["evidence"] for t in reviewer.calls[1]}
    assert second["c1"] == ["민법 제1조", "민법 제2조", *ALWAYS]
    assert second["c2"] == ["민법 제1조", *ALWAYS]
    assert all(r["status"] == "통과" for r in state["report"])


def test_holds_only_the_clause_that_fails_three_times():
    state, _ = run(Reviewer(), Evaluator(c1=[GOOD], c2=[BAD, BAD, BAD]))
    assert [r["status"] for r in state["report"]] == ["통과", "보류"]
    held = state["report"][1]
    assert held["verdict"] == "판단 보류" and held["attempts"] == 3 and held["citations"] == []


def test_unknown_citation_never_reaches_claude():
    evaluator = Evaluator()
    state, _ = run(Reviewer(citations=["민법 제999조"]), evaluator)
    assert evaluator.calls == []
    assert all(r["status"] == "보류" for r in state["report"])


def test_reviewer_error_holds_everything():
    def broken(tasks, articles):
        raise TimeoutError
    state, _ = run(broken, Evaluator())
    assert all(r["status"] == "보류" and "작성 모델 오류" in r["reason"] for r in state["report"])


def test_evaluator_error_keeps_clauses_already_passed():
    class Flaky(Evaluator):
        def __call__(self, tasks, articles):
            if self.calls:
                raise TimeoutError
            return super().__call__(tasks, articles)
    state, _ = run(Reviewer(), Flaky(c1=[GOOD], c2=[BAD]))
    assert [r["status"] for r in state["report"]] == ["통과", "보류"]


def test_tokens_spent_on_unusable_answers_are_kept():
    def refused(tasks, articles):
        raise ModelError("x", [{"model": "m"}])
    state, _ = run(refused, Evaluator())
    assert state["usage"] == [{"model": "m"}] and all(r["status"] == "보류" for r in state["report"])
    state, _ = run(Reviewer(), refused)
    assert state["usage"] == [{"model": "o"}, {"model": "m"}] and all(r["status"] == "보류" for r in state["report"])


@pytest.mark.parametrize("draft,ok", [
    (None, False),
    ({"verdict": "위법", "citations": []}, False),
    ({"verdict": "적정", "citations": []}, True),
    ({"verdict": "적정", "citations": ["민법 제2조"]}, False),
])
def test_check_citations(draft, ok):
    assert (check_citations(draft, ["민법 제1조"]) == "") is ok


def test_stream_reports_each_node_and_what_comes_next():
    graph = build_graph(Index(), Reviewer(), Evaluator(c1=[BAD, GOOD], c2=[GOOD]))
    events = list(stream_events(graph, TWO))
    assert [(e["node"], e["next"]) for e in events] == [
        ("split", "retrieve"), ("retrieve", "review"), ("review", "evaluate"), ("evaluate", "review"),
        ("review", "evaluate"), ("evaluate", "report"), ("report", "end")]


def with_cache(cache, reviewer, evaluator, text=TWO):
    index = Index()
    return list(stream_events(build_graph(index, reviewer, evaluator, cache=cache), text)), index


def test_second_review_of_the_same_contract_calls_no_model():
    cache = Cache()
    first, _ = with_cache(cache, Reviewer(reason="확인"), Evaluator(c1=[GOOD], c2=[GOOD]))
    reviewer = Reviewer(reason="확인")
    events, index = with_cache(cache, reviewer, Evaluator())
    assert [(e["node"], e["next"]) for e in events] == [("split", "report"), ("report", "end")]
    assert events[0]["reused"] == ["c1", "c2"] and "reused" not in first[0]
    assert reviewer.calls == [] and index.calls == []
    keep = ("verdict", "reason", "citations", "status")
    assert [[r[k] for k in keep] for r in events[-1]["report"]] == [[r[k] for k in keep] for r in first[-1]["report"]]


def test_only_new_clauses_are_sent_and_ids_follow_the_new_contract():
    cache = Cache()
    with_cache(cache, Reviewer(reason="확인"), Evaluator(c1=[GOOD], c2=[GOOD]))
    reviewer = Reviewer(citations=[], reason="확인")
    events, index = with_cache(cache, reviewer, Evaluator(c1=[GOOD]), "1. 새 조건\n2. 첫째 조건")
    assert events[0]["reused"] == ["c2"] and index.calls == [["새 조건"]]
    assert events[0]["drafts"]["c2"]["clause_id"] == "c2"
    assert [t["id"] for t in reviewer.calls[0]] == ["c1"]


def test_held_clause_is_reviewed_again():
    cache = Cache()
    with_cache(cache, Reviewer(reason="확인"), Evaluator(c1=[GOOD], c2=[BAD, BAD, BAD]))
    assert len(cache) == 1
    events, _ = with_cache(cache, Reviewer(reason="확인"), Evaluator(c2=[GOOD]))
    assert events[0]["reused"] == ["c1"]
    assert all(r["status"] == "통과" for r in events[-1]["report"])


def test_without_a_cache_everything_is_reviewed():
    for _ in range(2):
        reviewer = Reviewer(reason="확인")
        run(reviewer, Evaluator(c1=[GOOD], c2=[GOOD]))
        assert len(reviewer.calls) == 1


def test_clause_that_leans_on_a_reused_one_is_sent_with_the_whole_contract():
    cache, text = Cache(), "1. 첫째 조건\n2. 전항의 비용은 임차인이 낸다."
    reviewer = Reviewer(reason="확인")
    with_cache(cache, reviewer, Evaluator(c1=[GOOD], c2=[GOOD]), text)
    assert all("contract" not in t for t in reviewer.calls[0])  # 모두 함께 보내면 더 붙일 것이 없다
    reviewer, evaluator = Reviewer(reason="확인"), Evaluator(c2=[BAD, GOOD])
    with_cache(cache, reviewer, evaluator, text)
    for sent in reviewer.calls:
        assert [t["id"] for t in sent] == ["c2"]
        assert sent[0]["contract"] == ["1 첫째 조건", "2 전항의 비용은 임차인이 낸다."]


def test_independent_clause_is_sent_alone():
    reviewer = Reviewer(reason="확인")
    run(reviewer, Evaluator(c1=[GOOD], c2=[BAD, GOOD]), "1. 첫째 조건\n2. 둘째 조건")
    assert "contract" not in reviewer.calls[1][0]
