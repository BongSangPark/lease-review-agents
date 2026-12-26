from agents.scoring import clause_rows, summarize


def sample(*golds):
    return {"id": "s", "clauses": [{"text": "t", "verdict": v, "articles": a} for v, a in golds]}


def events(*clauses):
    """clauses: (초안 판정, 첫 평가 통과, 최종 판정)"""
    return [
        {"node": "retrieve", "evidence": {f"c{i}": ["민법 제1조"] for i, _ in enumerate(clauses, 1)}},
        {"node": "evaluate", "history": [
            {"clause_id": f"c{i}", "draft": {"verdict": d, "citations": ["민법 제1조"]}, "check": {"passed": p}}
            for i, (d, p, _) in enumerate(clauses, 1)]},
        {"node": "report", "report": [
            {"id": f"c{i}", "label": str(i), "verdict": f, "attempts": 1,
             "citations": [] if f == "판단 보류" else [{"id": "민법 제1조"}]}
            for i, (_, _, f) in enumerate(clauses, 1)]},
    ]


def test_draft_and_final_are_scored_separately():
    rows = clause_rows(
        sample(("위법", ["민법 제1조"]), ("적정", []), ("위법", ["민법 제2조"])),
        events(("주의", False, "위법"), ("주의", True, "주의"), ("위법", False, "판단 보류")))
    result = summarize(rows, [{"model": "m", "input": 1, "output": 2, "seconds": 0.5}] * 2)
    assert result["draft"]["accuracy"]["hits"] == 1
    assert result["final"]["accuracy"] == {"hits": 1, "total": 3, "rate": 0.333}
    assert result["final"]["accuracy_decided"]["total"] == 2
    assert result["final"]["illegal_recall"] == {"hits": 1, "total": 2, "rate": 0.5}
    assert result["final"]["false_alarm"]["hits"] == 1
    assert result["retrieval"] == {"hits": 1, "total": 2, "rate": 0.5}
    assert result["first_pass"]["hits"] == 1 and result["held"]["hits"] == 1
    assert result["models"]["m"] == {"calls": 2, "input": 2, "output": 4, "seconds": 1.0}
