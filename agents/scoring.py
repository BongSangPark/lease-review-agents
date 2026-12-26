"""정답셋과 실행 기록을 비교해 지표를 계산한다. 모델을 호출하지 않는다."""

HELD = "판단 보류"


def clause_rows(sample: dict, events: list[dict]) -> list[dict]:
    """조항마다 정답, OpenAI 첫 초안, 평가 루프 후 최종 결과를 나란히 놓는다."""
    history = [h for e in events for h in e.get("history", [])]
    report = next(e["report"] for e in reversed(events) if e.get("report"))
    first_search = next(e["evidence"] for e in events if e["node"] == "retrieve")
    rows = []
    for gold, final in zip(sample["clauses"], report, strict=True):
        tries = [h for h in history if h["clause_id"] == final["id"]]
        first = tries[0] if tries else None
        draft = (first or {}).get("draft") or {}
        rows.append({
            "sample": sample["id"], "clause": final["label"], "text": gold["text"],
            "expected": gold["verdict"], "expected_articles": gold["articles"],
            "draft": draft.get("verdict", HELD), "draft_citations": draft.get("citations", []),
            "final": final["verdict"], "final_citations": [c["id"] for c in final["citations"]],
            "retrieved": first_search[final["id"]], "attempts": final["attempts"],
            "first_passed": bool(first and first["check"]["passed"]),
        })
    return rows


def _rate(hits: int, total: int) -> dict:
    return {"hits": hits, "total": total, "rate": round(hits / total, 3) if total else None}


def _judge(rows: list[dict], key: str) -> dict:
    decided = [r for r in rows if r[key] != HELD]
    illegal = [r for r in rows if r["expected"] == "위법"]
    normal = [r for r in rows if r["expected"] == "적정"]
    cited = [r for r in rows if r["expected_articles"]]
    return {
        "accuracy": _rate(sum(r[key] == r["expected"] for r in rows), len(rows)),
        "accuracy_decided": _rate(sum(r[key] == r["expected"] for r in decided), len(decided)),
        "illegal_recall": _rate(sum(r[key] == "위법" for r in illegal), len(illegal)),
        "false_alarm": _rate(sum(r[key] in ("위법", "주의") for r in normal), len(normal)),
        "citation": _rate(sum(bool(set(r["expected_articles"]) & set(r[f"{key}_citations"])) for r in cited), len(cited)),
    }


def summarize(rows: list[dict], usage: list[dict]) -> dict:
    expected = [(r, a) for r in rows for a in r["expected_articles"]]
    models: dict[str, dict] = {}
    for call in usage:
        total = models.setdefault(call["model"], {"calls": 0, "input": 0, "output": 0, "seconds": 0.0})
        total["calls"] += 1
        for key in ("input", "output", "seconds"):
            total[key] = round(total[key] + call[key], 1)
    return {
        "draft": _judge(rows, "draft"), "final": _judge(rows, "final"),
        "retrieval": _rate(sum(a in r["retrieved"] for r, a in expected), len(expected)),
        "first_pass": _rate(sum(r["first_passed"] for r in rows), len(rows)),
        "final_pass": _rate(sum(r["final"] != HELD for r in rows), len(rows)),
        "held": _rate(sum(r["final"] == HELD for r in rows), len(rows)),
        "models": models,
    }
