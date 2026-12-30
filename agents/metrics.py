"""운영 기록. 검토와 파일 읽기마다 시간·토큰·비용·결과만 SQLite에 남긴다.

계약서 본문, 판정 이유, 파일 이름, 접속 주소는 저장하지 않는다. 오류도 종류 이름만 남긴다.
"""

import logging
import os
import sqlite3
import statistics
import time
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import ROOT
from .contract import ContractError
from .pricing import cost

KEEP_DAYS = 90
RECENT = 20
SEOUL = timezone(timedelta(hours=9))
SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, at REAL NOT NULL, kind TEXT NOT NULL, outcome TEXT NOT NULL,
    error TEXT NOT NULL, clauses INTEGER NOT NULL, held INTEGER NOT NULL, seconds REAL NOT NULL, reused INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS steps (run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE, name TEXT NOT NULL, seconds REAL NOT NULL);
CREATE TABLE IF NOT EXISTS calls (run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE, step TEXT NOT NULL, model TEXT NOT NULL,
    input INTEGER NOT NULL, cached INTEGER NOT NULL, output INTEGER NOT NULL, seconds REAL NOT NULL, cost REAL);
CREATE TABLE IF NOT EXISTS visits (day TEXT PRIMARY KEY, count INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS runs_at ON runs(at);
CREATE INDEX IF NOT EXISTS steps_run ON steps(run_id);
CREATE INDEX IF NOT EXISTS calls_run ON calls(run_id);
"""
log = logging.getLogger(__name__)


@dataclass
class Run:
    kind: str
    steps: list[tuple[str, float]] = field(default_factory=list)
    calls: list[tuple[str, dict]] = field(default_factory=list)  # (단계, 모델 호출)
    clauses: int = 0
    held: int = 0
    reused: int = 0  # 저장된 판정을 쓴 조항
    error: str = ""


def path() -> Path:
    folder = os.getenv("STATE_DIRECTORY")  # systemd의 StateDirectory
    return Path(os.getenv("METRICS_DB") or (Path(folder) if folder else ROOT) / "metrics.sqlite")


def _open() -> sqlite3.Connection:
    db = sqlite3.connect(path(), timeout=1)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(SCHEMA)
        if "reused" not in [column["name"] for column in db.execute("PRAGMA table_info(runs)")]:  # 캐시를 넣기 전에 만든 파일
            try:
                db.execute("ALTER TABLE runs ADD COLUMN reused INTEGER NOT NULL DEFAULT 0")
            except sqlite3.OperationalError as error:  # 다른 요청이 먼저 추가했다
                if "duplicate column" not in str(error):
                    raise
    except Exception:
        db.close()
        raise
    return db


def visits(last: str) -> tuple[str, int]:
    """오늘(서울 시간) 날짜와 방문 수. last는 이 브라우저가 마지막으로 센 날짜다. 누가 왔는지는 남기지 않고 날짜별 숫자만 둔다."""
    now = datetime.fromtimestamp(time.time(), SEOUL)
    today = f"{now:%Y-%m-%d}"
    with closing(_open()) as db, db:
        if last != today:
            db.execute("INSERT INTO visits VALUES (?, 1) ON CONFLICT(day) DO UPDATE SET count = count + 1", (today,))
            db.execute("DELETE FROM visits WHERE day < ?", (f"{now - timedelta(days=KEEP_DAYS):%Y-%m-%d}",))
        found = db.execute("SELECT count FROM visits WHERE day = ?", (today,)).fetchone()
    return today, found[0] if found else 0


def _save(run: Run, at: float, seconds: float, outcome: str) -> None:
    """기록하지 못해도 검토는 계속되어야 하므로 오류를 밖으로 내보내지 않는다."""
    try:
        with closing(_open()) as db, db:
            db.execute("DELETE FROM runs WHERE at < ?", (at - KEEP_DAYS * 86400,))
            run_id = db.execute("INSERT INTO runs (at, kind, outcome, error, clauses, held, seconds, reused) VALUES (?,?,?,?,?,?,?,?)",
                                (at, run.kind, outcome, run.error, run.clauses, run.held, seconds, run.reused)).lastrowid
            db.executemany("INSERT INTO steps VALUES (?,?,?)", [(run_id, name, took) for name, took in run.steps])
            db.executemany("INSERT INTO calls VALUES (?,?,?,?,?,?,?,?)", [
                (run_id, step, c["model"], c["input"], c.get("cached", 0), c["output"], c["seconds"], cost(c))
                for step, c in run.calls])
    except Exception as error:  # noqa: BLE001
        log.error("metrics not saved: %s", type(error).__name__)


@contextmanager
def track(kind: str):
    """블록이 끝나면 결과를 저장한다. 예외는 그대로 다시 나간다."""
    run, at, began, outcome = Run(kind), time.time(), time.perf_counter(), ""
    try:
        yield run
    except GeneratorExit:
        outcome = "중단"
        raise
    except ContractError:
        outcome = "입력 오류"
        raise
    except BaseException as error:
        run.error = type(error).__name__
        raise
    finally:
        _save(run, at, time.perf_counter() - began,
              outcome or ("오류" if run.error else "일부 보류" if run.held else "정상"))


def watch(events):
    """검토 이벤트를 그대로 내보내면서 기록한다. 받는 쪽이 쓴 시간은 단계 시간에 넣지 않는다."""
    with track("검토") as run:
        since = time.perf_counter()
        for event in events:
            run.steps.append((event["node"], time.perf_counter() - since))
            run.calls += [(event["node"], call) for call in event.get("usage", [])]
            run.error = event.get("error") or run.error
            if event["node"] == "split":
                run.clauses = len(event.get("clauses", []))
                run.reused = len(event.get("reused", []))
            if event.get("report"):
                run.held = sum(row["status"] == "보류" for row in event["report"])
            yield event
            since = time.perf_counter()


def blocked(kind: str, reason: str) -> None:
    """모델을 부르기 전에 막은 요청. 종류만 남긴다."""
    _save(Run(kind, error=reason), time.time(), 0, "차단")


def _today() -> datetime:
    return datetime.now(SEOUL).replace(hour=0, minute=0, second=0, microsecond=0)


def spent_today() -> float:
    with closing(_open()) as db:
        return db.execute("SELECT coalesce(sum(cost), 0) FROM calls JOIN runs ON runs.id = run_id WHERE at >= ?",
                          (_today().timestamp(),)).fetchone()[0]


def summary(days: int) -> dict:
    """오늘을 포함한 최근 days일(서울 시간)의 집계."""
    start = _today() - timedelta(days=days - 1)
    since = (start.timestamp(),)
    with closing(_open()) as db:
        rows = [dict(r) for r in db.execute(
            "SELECT runs.*, (SELECT sum(cost) FROM calls WHERE run_id = runs.id) AS cost,"
            " (SELECT count(*) FROM calls WHERE run_id = runs.id AND cost IS NULL) AS unpriced"
            " FROM runs WHERE at >= ? ORDER BY at DESC, id DESC", since)]
        steps = db.execute(
            "SELECT name, sum(steps.seconds) AS seconds FROM steps JOIN runs ON runs.id = run_id"
            " WHERE at >= ? AND kind = '검토' GROUP BY name ORDER BY min(steps.rowid)", since).fetchall()
        models = [dict(r) for r in db.execute(
            "SELECT model, count(*) AS calls, sum(input) AS input, sum(cached) AS cached, sum(output) AS output,"
            " round(sum(calls.seconds), 1) AS seconds, sum(cost) AS cost FROM calls JOIN runs ON runs.id = run_id"
            " WHERE at >= ? GROUP BY model ORDER BY sum(cost) DESC", since)]
    runs = [r for r in rows if r["outcome"] != "차단"]
    daily = {f"{start + timedelta(days=i):%Y-%m-%d}": {"cost": 0.0, "runs": 0} for i in range(days)}
    for run in runs:
        day = daily.get(f"{datetime.fromtimestamp(run['at'], SEOUL):%Y-%m-%d}")
        if day:
            day["cost"] += run["cost"] or 0
            day["runs"] += 1
    reviews = [r for r in runs if r["kind"] == "검토"]
    finished = [r["seconds"] for r in reviews if r["outcome"] in ("정상", "일부 보류")]
    return {
        "days": days, "runs": len(runs), "reviews": len(reviews),
        "errors": sum(r["outcome"] == "오류" for r in runs),
        "cost": sum(r["cost"] or 0 for r in runs), "unpriced": sum(r["unpriced"] for r in runs),
        "cost_per_review": sum(r["cost"] or 0 for r in reviews) / len(reviews) if reviews else None,
        "median_seconds": round(statistics.median(finished), 1) if finished else None,
        "clauses": sum(r["clauses"] for r in reviews), "reused": sum(r["reused"] for r in reviews),
        "blocked": dict(Counter(r["error"] for r in rows if r["outcome"] == "차단").most_common()),
        "today_cost": list(daily.values())[-1]["cost"],
        "daily": [{"date": date, **values} for date, values in daily.items()],
        "steps": [{"name": s["name"], "seconds": round(s["seconds"] / len(reviews), 1)} for s in steps],
        "models": models,
        "recent": [{k: r[k] for k in ("at", "kind", "outcome", "error", "clauses", "reused", "held", "seconds", "cost", "unpriced")}
                   for r in rows[:RECENT]],
    }
