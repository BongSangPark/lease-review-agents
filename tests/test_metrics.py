import json
import sqlite3
import time

import pytest

from agents import metrics
from agents.cache import Cache
from agents.contract import ContractError
from agents.graph import build_graph, stream_events
from tests.test_graph import BAD, GOOD, TWO, Evaluator, Index, Reviewer

CALL = {"model": "gpt-6.1-terra", "input": 1000, "cached": 0, "output": 200, "seconds": 1.5}  # $0.002


class Priced(Reviewer):
    def __call__(self, tasks, articles):
        return super().__call__(tasks, articles)[0], [CALL]


class PricedEvaluator(Evaluator):
    def __call__(self, tasks, articles):
        return super().__call__(tasks, articles)[0], [CALL]


def review(evaluator, reviewer=None, text=TWO):
    return list(metrics.watch(stream_events(build_graph(Index(), reviewer or Priced(), evaluator), text)))


def test_review_is_recorded_with_cost_and_steps():
    events = review(PricedEvaluator(c1=[GOOD], c2=[GOOD]))
    assert events[-1]["node"] == "report"
    data = metrics.summary(7)
    assert (data["runs"], data["reviews"], data["errors"], data["unpriced"]) == (1, 1, 0, 0)
    assert data["cost"] == data["cost_per_review"] == pytest.approx(0.004)
    assert [s["name"] for s in data["steps"]] == ["split", "retrieve", "review", "evaluate", "report"]
    assert data["models"] == [{"model": "gpt-6.1-terra", "calls": 2, "input": 2000, "cached": 0, "output": 400,
                               "seconds": 3.0, "cost": pytest.approx(0.004)}]
    last = data["recent"][0]
    assert (last["kind"], last["outcome"], last["clauses"], last["held"]) == ("검토", "정상", 2, 0)
    assert data["daily"][-1]["runs"] == 1 and data["daily"][-1]["cost"] == pytest.approx(0.004)


def test_held_clauses_are_not_an_error():
    review(PricedEvaluator(c1=[GOOD], c2=[BAD, BAD, BAD]))
    data = metrics.summary(1)
    assert data["errors"] == 0
    assert (data["recent"][0]["outcome"], data["recent"][0]["held"]) == ("일부 보류", 1)


def test_model_error_is_counted():
    def broken(tasks, articles):
        raise TimeoutError("비밀 계약 내용")
    review(Evaluator(), broken)
    data = metrics.summary(1)
    assert data["errors"] == 1 and data["recent"][0]["outcome"] == "오류"
    assert "TimeoutError" in data["recent"][0]["error"]


def test_closing_the_page_keeps_what_was_spent():
    stream = metrics.watch(stream_events(build_graph(Index(), Priced(), PricedEvaluator(c1=[GOOD], c2=[GOOD])), TWO))
    while next(stream)["node"] != "review":
        pass
    stream.close()
    data = metrics.summary(1)
    assert data["recent"][0]["outcome"] == "중단" and data["errors"] == 0
    assert data["cost"] == pytest.approx(0.002)


def test_nothing_from_the_contract_is_stored(metrics_db):
    def fail():
        yield {"node": "split", "clauses": [{"id": "c1", "label": "1", "text": "비밀 조항"}]}
        raise RuntimeError("비밀 오류")
    with pytest.raises(RuntimeError):
        list(metrics.watch(fail()))
    review(PricedEvaluator(c1=[GOOD]), text="1. 비밀 조항")
    raw = metrics_db.read_bytes()
    assert "비밀".encode() not in raw and "1회차".encode() not in raw
    assert metrics.summary(1)["recent"][1]["error"] == "RuntimeError"


def test_review_goes_on_when_nothing_can_be_saved(monkeypatch, tmp_path):
    monkeypatch.setenv("METRICS_DB", str(tmp_path))  # 폴더라서 열 수 없다
    assert review(PricedEvaluator(c1=[GOOD], c2=[GOOD]))[-1]["node"] == "report"


def test_no_records_yet():
    data = metrics.summary(7)
    assert (data["runs"], data["errors"], data["cost"], data["reviews"]) == (0, 0, 0, 0)
    assert data["cost_per_review"] is None and data["median_seconds"] is None
    assert len(data["daily"]) == 7 and data["steps"] == data["models"] == data["recent"] == []
    json.dumps(data)


def test_old_records_are_removed(metrics_db):
    with metrics.track("검토"):
        pass
    with sqlite3.connect(metrics_db) as db:
        db.execute("UPDATE runs SET at = ?", (time.time() - 91 * 86400,))
    db.close()
    with metrics.track("검토"):
        pass
    with sqlite3.connect(metrics_db) as db:
        assert db.execute("SELECT count(*) FROM runs").fetchone() == (1,)
    db.close()


def test_unknown_price_is_reported():
    with metrics.track("검토") as run:
        run.calls += [("review", {**CALL, "model": "new-model"}), ("review", CALL)]
    data = metrics.summary(1)
    assert data["unpriced"] == 1 and data["cost"] == pytest.approx(0.002)
    assert next(m for m in data["models"] if m["model"] == "new-model")["cost"] is None


def test_step_time_adds_up_retries_and_skips_the_reader(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(metrics.time, "perf_counter", lambda: clock[0])

    def events():
        for node, took in (("review", 2), ("evaluate", 3), ("review", 4)):
            clock[0] += took
            yield {"node": node}
    for _ in metrics.watch(events()):
        clock[0] += 100  # 받는 쪽이 쓴 시간
    with metrics.track("검토") as run:
        run.steps.append(("review", 2))
    assert metrics.summary(1)["steps"] == [{"name": "review", "seconds": 4.0}, {"name": "evaluate", "seconds": 1.5}]


def test_bad_input_is_not_a_service_error():
    with pytest.raises(ContractError):
        with metrics.track("파일 읽기") as run:
            run.calls.append(("extract", CALL))
            raise ContractError("조항을 찾지 못했습니다.")
    data = metrics.summary(1)
    assert (data["runs"], data["reviews"], data["errors"]) == (1, 0, 0)
    assert data["recent"][0]["outcome"] == "입력 오류" and data["cost"] == pytest.approx(0.002)


def test_locked_database_does_not_hold_up_the_review(metrics_db):
    with metrics.track("검토"):
        pass
    other = sqlite3.connect(metrics_db)
    other.execute("BEGIN EXCLUSIVE")
    began = time.perf_counter()
    with metrics.track("검토"):
        pass
    other.close()
    assert time.perf_counter() - began < 2.5


def test_reused_clauses_are_counted_and_cost_nothing():
    cache = Cache()
    for text in (TWO, TWO + "\n3. 셋째 조건"):
        graph = build_graph(Index(), Priced(reason="확인"), PricedEvaluator(c1=[GOOD], c2=[GOOD], c3=[GOOD]), cache=cache)
        list(metrics.watch(stream_events(graph, text)))
    list(metrics.watch(stream_events(build_graph(Index(), Priced(reason="확인"), PricedEvaluator(), cache=cache), TWO)))
    with metrics.track("파일 읽기") as run:
        run.clauses = 9
    data = metrics.summary(1)
    assert (data["reused"], data["clauses"]) == (4, 7)  # 파일 읽기의 조항은 세지 않는다
    assert [r["reused"] for r in data["recent"]] == [0, 2, 2, 0]
    assert data["recent"][1]["cost"] is None and data["recent"][1]["outcome"] == "정상"


def test_records_made_before_the_cache_still_open(metrics_db):
    old = sqlite3.connect(metrics_db)
    old.executescript(metrics.SCHEMA.replace(", reused INTEGER NOT NULL DEFAULT 0", ""))
    old.execute("INSERT INTO runs (at, kind, outcome, error, clauses, held, seconds) VALUES (?,?,?,?,?,?,?)",
                (time.time(), "검토", "정상", "", 7, 0, 20.0))
    old.commit()
    assert "reused" not in [c[1] for c in old.execute("PRAGMA table_info(runs)")]
    old.close()
    with metrics.track("검토") as run:
        run.reused = 3
    assert [r["reused"] for r in metrics.summary(1)["recent"]] == [3, 0]


def test_two_first_requests_can_upgrade_the_file_at_once(metrics_db):
    from concurrent.futures import ThreadPoolExecutor
    for i in range(20):
        metrics_db.unlink(missing_ok=True)
        old = sqlite3.connect(metrics_db)
        old.executescript(metrics.SCHEMA.replace(", reused INTEGER NOT NULL DEFAULT 0", ""))
        old.close()
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda _: metrics._open().close(), range(4)))


def test_blocked_requests_are_counted_apart():
    review(PricedEvaluator(c1=[GOOD], c2=[GOOD]))
    metrics.blocked("검토", "지시문")
    metrics.blocked("검토", "지시문")
    metrics.blocked("파일 읽기", "비용 한도")
    data = metrics.summary(1)
    assert data["blocked"] == {"지시문": 2, "비용 한도": 1}
    assert (data["runs"], data["reviews"], data["errors"]) == (1, 1, 0)  # 막은 요청은 평균과 오류율을 흐리지 않는다
    assert data["cost_per_review"] == pytest.approx(0.004) and data["steps"][0]["name"] == "split"
    assert [(r["outcome"], r["error"]) for r in data["recent"][:2]] == [("차단", "비용 한도"), ("차단", "지시문")]


def test_only_todays_cost_counts_toward_the_limit(metrics_db):
    assert metrics.spent_today() == 0
    with metrics.track("파일 읽기") as run:
        run.calls.append(("extract", CALL))
    with sqlite3.connect(metrics_db) as db:
        db.execute("UPDATE runs SET at = at - 86400")
    db.close()
    review(PricedEvaluator(c1=[GOOD], c2=[GOOD]))
    assert metrics.spent_today() == pytest.approx(0.004)
    data = metrics.summary(7)
    assert data["today_cost"] == pytest.approx(0.004) and data["cost"] == pytest.approx(0.006)
