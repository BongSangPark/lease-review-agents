import pytest
from fastapi.testclient import TestClient

import api.index as server
from agents import admin
from agents.graph import build_graph
from tests.test_graph import GOOD, Index
from tests.test_metrics import Priced, PricedEvaluator

PASSWORD = "correct horse battery"
STORED = admin.hash_password(PASSWORD)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ADMIN_ID", "owner")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", STORED)
    monkeypatch.setenv("DEMO_CODE", "open")
    monkeypatch.delenv("PUBLIC_PATH", raising=False)
    admin._failed.clear()
    return TestClient(server.app)


def login(client, name="owner", password=PASSWORD, address="1.1.1.1"):
    return client.post("/api/admin/login", json={"id": name, "password": password}, headers={"x-real-ip": address})


def test_login_opens_operations_and_logout_closes_them(client):
    assert client.get("/api/admin").json() == {"admin": False} and client.get("/api/ops").status_code == 401
    assert login(client).status_code == 200
    assert client.get("/api/admin").json() == {"admin": True} and client.get("/api/ops").status_code == 200
    client.post("/api/admin/logout")
    assert client.get("/api/admin").json() == {"admin": False} and client.get("/api/ops").status_code == 401


def test_access_code_does_not_open_operations(client):
    assert client.get("/api/ops", headers={"x-demo-code": "open"}).status_code == 401


def test_admin_reviews_without_the_access_code(client, monkeypatch):
    monkeypatch.setattr(server, "get_graph", lambda: build_graph(Index(), Priced(), PricedEvaluator(c1=[GOOD])))
    body = {"text": "1. 월세 조건", "code": ""}
    assert client.post("/api/review", json=body).status_code == 403
    assert client.post("/api/extract", content="{}").status_code == 403
    login(client)
    assert client.post("/api/review", json=body).status_code == 200
    assert client.post("/api/extract", content="{}").status_code == 422  # 코드는 통과하고 내용이 비어 거부된다


@pytest.mark.parametrize("name,password", [("owner", "wrong"), ("other", PASSWORD), ("한글", "비밀번호"), ("", "")])
def test_wrong_login_does_not_say_which_part_is_wrong(client, name, password):
    response = login(client, name, password)
    assert response.status_code == 401 and response.json()["detail"] == "아이디나 비밀번호가 맞지 않습니다."
    assert "set-cookie" not in response.headers


def test_guessing_is_limited_per_address(client):
    for _ in range(admin.TRIES):
        assert login(client, password="wrong").status_code == 401
    assert login(client).status_code == 429
    assert login(client, address="2.2.2.2").status_code == 200


def test_limit_ends_after_a_while(client, monkeypatch):
    for _ in range(admin.TRIES):
        login(client, password="wrong")
    now = admin.time.time()
    monkeypatch.setattr(admin.time, "time", lambda: now + admin.WINDOW + 1)
    assert login(client).status_code == 200


@pytest.mark.parametrize("change", ["forged", "expired", "new password"])
def test_session_stops_working(client, monkeypatch, change):
    token = admin.issue()
    assert admin.valid(token)
    if change == "forged":
        until, signature = token.split(".")
        assert not admin.valid(f"{int(until) + 1}.{signature}") and not admin.valid("x") and not admin.valid("") and not admin.valid("가.나")
        return
    if change == "expired":
        now = admin.time.time()
        monkeypatch.setattr(admin.time, "time", lambda: now + admin.SESSION + 1)
    else:
        monkeypatch.setenv("ADMIN_PASSWORD_HASH", admin.hash_password("another password"))
    assert not admin.valid(token)


def test_login_is_closed_until_an_account_is_set(client, monkeypatch):
    token = admin.issue()
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", "")
    assert login(client).status_code == 503 and login(client, password="").status_code == 503
    assert not admin.valid(token) and client.get("/api/ops").status_code == 401


def test_cookie_stays_inside_this_app(client, monkeypatch):
    plain = login(client).headers["set-cookie"].lower()
    assert "httponly" in plain and "samesite=strict" in plain and "path=/;" in plain and "secure" not in plain
    monkeypatch.setenv("PUBLIC_PATH", "/lease/")
    served = login(client).headers["set-cookie"].lower()
    assert "path=/lease/;" in served and "secure" in served


def test_hash_does_not_contain_the_password_and_is_salted():
    assert PASSWORD not in STORED and admin.hash_password(PASSWORD) != STORED and "$" not in STORED
