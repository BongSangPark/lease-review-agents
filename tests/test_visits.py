"""상단에 보여 주는 오늘 방문 수."""

import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import api.index as server
from agents import metrics


@pytest.fixture(autouse=True)
def visitor(monkeypatch):
    monkeypatch.delitem(server.app.dependency_overrides, server.signed_in)  # 로그인하기 전 화면에서도 센다
    monkeypatch.delenv("PUBLIC_PATH", raising=False)


def visit(client):
    response = client.post("/api/visit")
    assert response.status_code == 200
    return response.json()["today"]


def test_each_browser_counts_once_until_it_has_been_away():
    first, second = TestClient(server.app), TestClient(server.app)
    assert [visit(first), visit(first), visit(second), visit(first)] == [1, 1, 2, 2]
    first.cookies.clear()  # 30분이 지나면 쿠키가 사라진다
    assert visit(first) == 3


def test_cookie_only_says_that_someone_was_here(monkeypatch):
    monkeypatch.setenv("PUBLIC_PATH", "/lease/")
    cookie = TestClient(server.app).post("/api/visit").headers["set-cookie"].lower()
    assert re.match(r"lease_visit=\d{4}-\d\d-\d\d;", cookie) and "max-age=1800" in cookie
    assert "path=/lease/;" in cookie and "secure" in cookie and "httponly" in cookie


def test_count_starts_again_at_midnight_in_seoul(monkeypatch):
    late = datetime(2026, 12, 30, 23, 59, tzinfo=metrics.SEOUL).timestamp()
    monkeypatch.setattr(metrics.time, "time", lambda: late)
    assert visit(TestClient(server.app)) == 1 and visit(TestClient(server.app)) == 2
    monkeypatch.setattr(metrics.time, "time", lambda: late + 120)
    assert visit(TestClient(server.app)) == 1


def test_a_visit_across_midnight_counts_for_the_new_day(monkeypatch):
    """어제 받은 쿠키가 남아 있어도 화면을 보고 있는 사람에게 0회라고 하지 않는다."""
    late = datetime(2026, 12, 30, 23, 59, tzinfo=metrics.SEOUL).timestamp()
    client = TestClient(server.app)
    monkeypatch.setattr(metrics.time, "time", lambda: late)
    assert visit(client) == 1
    monkeypatch.setattr(metrics.time, "time", lambda: late + 120)
    assert visit(client) == 1 and visit(client) == 1


def test_only_a_number_per_day_is_stored_and_old_days_are_removed():
    with closing(metrics._open()) as db, db:
        db.execute("INSERT INTO visits VALUES ('2020-01-01', 9)")
    TestClient(server.app).post("/api/visit", headers={"x-real-ip": "7.7.7.7"})
    with closing(sqlite3.connect(os.environ["METRICS_DB"])) as db:
        rows = db.execute("SELECT * FROM visits").fetchall()
    assert len(rows) == 1 and rows[0][1] == 1 and len(rows[0]) == 2


def test_broken_storage_does_not_break_the_page(monkeypatch, tmp_path):
    monkeypatch.setenv("METRICS_DB", str(tmp_path))  # 폴더라서 열 수 없다
    response = TestClient(server.app).post("/api/visit")
    assert response.status_code == 503 and "set-cookie" not in response.headers


@pytest.mark.parametrize("page", ["index.html", "member.html"])
def test_pages_show_it(page):
    text = (server.ROOT / "public" / page).read_text(encoding="utf-8")
    assert "오늘 방문 수" in text and '"api/visit"' in text
