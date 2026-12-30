"""접속 코드 없이 누구나 쓰는 무료 모드(FREE_REVIEW=1)."""

import base64

import pytest
from fastapi.testclient import TestClient

import api.index as server
from agents import guard, metrics
from agents.graph import build_graph
from tests.test_graph import GOOD, Evaluator, Index, Reviewer

client = TestClient(server.app)
BODY = {"text": "1. 전입신고를 하지 않는다."}


@pytest.fixture(autouse=True)
def graph(monkeypatch):
    monkeypatch.setenv("DEMO_CODE", "open")
    monkeypatch.setenv("FREE_REVIEW", "1")
    monkeypatch.setattr(server, "get_graph", lambda: build_graph(Index(), Reviewer(), Evaluator(c1=[GOOD])))


def test_anyone_can_review_and_the_page_knows_it():
    assert client.get("/api/samples").json()["needs_code"] is False
    response = client.post("/api/review", json=BODY)
    assert response.status_code == 200 and '"report"' in response.text


def test_anyone_can_upload():
    files = [base64.b64encode(b"not a contract").decode()]
    assert client.post("/api/extract", json={"files": files}).status_code == 422  # 코드(403)가 아니라 파일 때문에 거절


@pytest.mark.parametrize("value", ["", "0"])
def test_the_code_comes_back_with_one_setting(monkeypatch, value):
    monkeypatch.setenv("FREE_REVIEW", value)
    assert client.get("/api/samples").json()["needs_code"] is True
    assert client.post("/api/review", json=BODY).status_code == 403
    assert client.post("/api/review", json={**BODY, "code": "open"}).status_code == 200


def test_too_many_at_once_are_asked_to_wait():
    """비용은 검토가 끝나야 합산되므로, 동시에 몰리면 하루 한도를 크게 넘을 수 있다."""
    for _ in range(server.MAX_RUNNING):
        assert server._running.acquire(blocking=False)
    try:
        response = client.post("/api/review", json=BODY)
        assert response.status_code == 429 and "잠시 후" in response.json()["detail"]
    finally:
        for _ in range(server.MAX_RUNNING):
            server._running.release()
    assert client.post("/api/review", json=BODY).status_code == 200


def test_every_ending_gives_the_place_back(monkeypatch):
    for _ in range(server.MAX_RUNNING + 1):
        assert client.post("/api/review", json=BODY).status_code == 200
    monkeypatch.setattr(guard, "DAILY_LIMIT_USD", 0)
    for _ in range(server.MAX_RUNNING + 1):
        assert client.post("/api/review", json=BODY).json()["detail"].startswith("오늘 쓸 수 있는")
    monkeypatch.setattr(guard, "DAILY_LIMIT_USD", 2)

    def broken():
        raise RuntimeError
    monkeypatch.setattr(server, "get_graph", broken)
    for _ in range(server.MAX_RUNNING + 1):
        assert client.post("/api/review", json=BODY).status_code == 200


def test_closed_when_the_cost_is_unknown(monkeypatch):
    def broken():
        raise OSError
    monkeypatch.setattr(metrics, "spent_today", broken)
    assert client.post("/api/review", json=BODY).status_code == 429
    monkeypatch.setenv("FREE_REVIEW", "")
    assert client.post("/api/review", json={**BODY, "code": "open"}).status_code == 200
