"""LangGraph: split → retrieve → review(OpenAI) → evaluate(Claude) → 통과·재작성·재검색·보류."""

import logging
import operator
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

from .cache import REFERENCE
from .config import MAX_ATTEMPTS
from .contract import split_clauses
from .retrieval import ALWAYS

log = logging.getLogger(__name__)
PENDING, PASSED, HELD = "검토 중", "통과", "보류"


class State(TypedDict, total=False):
    contract: str
    clauses: list[dict]            # {id, label, text}
    evidence: dict[str, list[str]]  # 조항 id → 조문 id
    queries: dict[str, str]        # 다시 검색할 조항 id → 검색어
    drafts: dict[str, dict]        # 조항 id → OpenAI의 최신 초안
    checks: dict[str, dict]        # 조항 id → 최신 평가
    status: dict[str, str]
    history: Annotated[list[dict], operator.add]
    usage: Annotated[list[dict], operator.add]
    attempt: int
    error: str
    next: str
    reused: list[str]              # 저장된 판정을 쓴 조항 id
    report: list[dict]


def check_citations(draft: dict | None, evidence: list[str]) -> str:
    """모델에 묻지 않고 코드로 확인할 수 있는 오류. 문제가 없으면 빈 문자열."""
    if draft is None:
        return "이 조항의 검토 결과가 빠졌습니다."
    if unknown := [c for c in draft["citations"] if c not in evidence]:
        return f"제공되지 않은 조문을 인용했습니다: {', '.join(unknown)}"
    if draft["verdict"] == "위법" and not draft["citations"]:
        return "위법 판정에는 근거 조문이 필요합니다."
    return ""


def passed(evaluation: dict) -> bool:
    return (evaluation["verdict_correct"] and evaluation["grounded"]
            and evaluation["citations_relevant"] and not evaluation["needs_more_evidence"])


def build_graph(index, reviewer, evaluator, max_attempts: int = MAX_ATTEMPTS, cache=None):
    """index: LawIndex, reviewer·evaluator: (tasks, articles) → (조항 id별 결과, usage), cache: 통과한 판정을 다시 쓸 Cache"""

    def pending(state):
        return [c for c in state["clauses"] if state["status"][c["id"]] == PENDING]

    def tasks(state, clauses):
        # 이미 통과한 조항은 보내지 않으므로, 다른 조항에 기대는 문장에는 계약서 전체를 붙인다
        alone = len(clauses) < len(state["clauses"])
        contract = [f"{c['label']} {c['text']}" for c in state["clauses"]]
        return [{
            **clause, "evidence": state["evidence"][clause["id"]],
            "draft": state.get("drafts", {}).get(clause["id"]),
            "feedback": state.get("checks", {}).get(clause["id"], {}).get("feedback", ""),
            **({"contract": contract} if alone and REFERENCE.search(clause["text"]) else {}),
        } for clause in clauses]

    def split(state):
        clauses = split_clauses(state["contract"])
        known = {c["id"]: found for c in clauses if cache is not None and (found := cache.get(c["text"]))}
        return {"clauses": clauses, "attempt": 0, "checks": {}, "reused": list(known),
                "evidence": {i: k["evidence"] for i, k in known.items()},
                "drafts": {i: {**k["draft"], "clause_id": i} for i, k in known.items()},
                "queries": {c["id"]: c["text"] for c in clauses if c["id"] not in known},
                "status": {c["id"]: PASSED if c["id"] in known else PENDING for c in clauses},
                "next": "report" if len(known) == len(clauses) else "retrieve"}

    def retrieve(state):
        ids = list(state["queries"])
        found = index.search([state["queries"][i] for i in ids])
        evidence = dict(state["evidence"])
        for clause_id, articles in zip(ids, found, strict=True):
            # 다시 검색할 때는 앞서 찾은 조문을 버리지 않고 더한다
            before = [a for a in evidence.get(clause_id, []) if a not in ALWAYS]
            evidence[clause_id] = [*dict.fromkeys([*before, *articles]), *ALWAYS]
        return {"evidence": evidence, "queries": {}, "next": "review"}

    def review(state):
        attempt = state["attempt"] + 1
        try:
            result, usage = reviewer(tasks(state, pending(state)), index.articles)
        except Exception as error:  # noqa: BLE001 — 어떤 모델 오류든 남은 조항만 보류한다
            log.warning("review failed: %s", type(error).__name__)
            return {"attempt": attempt, "error": f"작성 모델 오류 ({type(error).__name__})",
                    "usage": getattr(error, "usage", []), "next": "hold"}
        drafts = dict(state["drafts"])
        for clause in pending(state):
            drafts[clause["id"]] = result.get(clause["id"])
        return {"attempt": attempt, "drafts": drafts, "usage": usage, "next": "evaluate"}

    def evaluate(state):
        waiting = pending(state)
        checks = dict(state["checks"])
        to_ask = []
        for clause in waiting:
            problem = check_citations(state["drafts"][clause["id"]], state["evidence"][clause["id"]])
            if problem:
                checks[clause["id"]] = {"passed": False, "by": "규칙", "feedback": problem, "search_query": ""}
            else:
                to_ask.append(clause)

        usage, error = [], ""
        if to_ask:
            try:
                result, usage = evaluator(tasks(state, to_ask), index.articles)
            except Exception as exc:  # noqa: BLE001
                log.warning("evaluate failed: %s", type(exc).__name__)
                result, usage = {}, getattr(exc, "usage", [])
                error = f"평가 모델 오류 ({type(exc).__name__})"
            for clause in to_ask:
                item = result.get(clause["id"])
                checks[clause["id"]] = (
                    {**item, "passed": passed(item), "by": "Claude"} if item else
                    {"passed": False, "by": "규칙", "feedback": error or "평가 결과가 빠졌습니다.", "search_query": ""})

        status = dict(state["status"])
        history, queries = [], {}
        for clause in waiting:
            clause_id, check = clause["id"], checks[clause["id"]]
            history.append({"clause_id": clause_id, "attempt": state["attempt"],
                            "draft": state["drafts"][clause_id], "check": check,
                            "evidence": state["evidence"][clause_id]})
            if check["passed"]:
                status[clause_id] = PASSED
                if cache is not None:
                    cache.put(clause, state["drafts"][clause_id], state["evidence"][clause_id],
                              state["clauses"], index.articles)
            elif check.get("needs_more_evidence") and check["search_query"].strip():
                queries[clause_id] = check["search_query"].strip()

        if PENDING not in status.values():
            following = "report"
        elif error or state["attempt"] >= max_attempts:
            following = "hold"
        else:
            following = "retrieve" if queries else "review"
        return {"checks": checks, "status": status, "history": history, "usage": usage,
                "queries": queries, "error": error, "next": following}

    def hold(state):
        return {"status": {k: HELD if v == PENDING else v for k, v in state["status"].items()}, "next": "report"}

    def report(state):
        rows = []
        for clause in state["clauses"]:
            clause_id = clause["id"]
            draft = state["drafts"].get(clause_id)
            ok = state["status"][clause_id] == PASSED
            rows.append({
                **clause, "status": state["status"][clause_id],
                "verdict": draft["verdict"] if ok else "판단 보류",
                "reason": draft["reason"] if ok else
                    state["checks"].get(clause_id, {}).get("feedback") or state.get("error", ""),
                "suggestion": draft["suggestion"] if ok else "",
                "citations": [index.articles[c] for c in draft["citations"]] if ok else [],
                "attempts": sum(h["clause_id"] == clause_id for h in state.get("history", [])),
            })
        return {"report": rows, "next": "end"}

    graph = StateGraph(State)
    for name, node in [("split", split), ("retrieve", retrieve), ("review", review),
                       ("evaluate", evaluate), ("hold", hold), ("report", report)]:
        graph.add_node(name, node)
    graph.add_edge(START, "split")
    graph.add_conditional_edges("split", lambda s: s["next"], ["retrieve", "report"])
    graph.add_edge("retrieve", "review")
    graph.add_conditional_edges("review", lambda s: s["next"], ["evaluate", "hold"])
    graph.add_conditional_edges("evaluate", lambda s: s["next"], ["report", "review", "retrieve", "hold"])
    graph.add_edge("hold", "report")
    graph.add_edge("report", END)
    return graph.compile()


def stream_events(graph, contract: str):
    """노드가 끝날 때마다 화면에 필요한 값만 내보낸다."""
    for update in graph.stream({"contract": contract}, stream_mode="updates"):
        for node, data in update.items():
            keys = ("clauses", "evidence", "drafts", "status", "history", "usage", "attempt", "error", "report", "reused")
            yield {"node": node, "next": data["next"],
                   **{k: data[k] for k in keys if data.get(k)}}
