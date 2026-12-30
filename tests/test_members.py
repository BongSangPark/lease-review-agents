"""회원가입, 로그인, 비밀번호 변경, 탈퇴."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api.index as server
from agents import admin, members

PASSWORD = "blue-river-42"
OWNER = "correct horse battery"
OWNER_HASH = admin.hash_password(OWNER)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setenv("ADMIN_ID", "owner")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", OWNER_HASH)
    monkeypatch.delenv("PUBLIC_PATH", raising=False)
    members._tries.clear()
    admin._failed.clear()


@pytest.fixture
def client():
    return TestClient(server.app)


def signup(client, name="minsu01", password=PASSWORD, agree=True, address="1.1.1.1"):
    return client.post("/api/signup", json={"id": name, "password": password, "agree": agree}, headers={"x-real-ip": address})


def login(client, name="minsu01", password=PASSWORD, address="1.1.1.1"):
    return client.post("/api/login", json={"id": name, "password": password}, headers={"x-real-ip": address})


def me(client):
    return client.get("/api/me").json()


def rows(query):
    with closing(sqlite3.connect(os.environ["MEMBERS_DB"])) as db:
        return db.execute(query).fetchall()


def test_signup_logs_in_and_logout_ends_it(client):
    assert me(client) == {"admin": False, "member": None}
    assert signup(client).status_code == 200
    assert me(client)["member"]["id"] == "minsu01"
    old = client.cookies[members.COOKIE]
    client.post("/api/logout")
    assert me(client)["member"] is None
    client.cookies.set(members.COOKIE, old)  # 쿠키를 베껴 두었어도 로그아웃하면 쓸 수 없다
    assert me(client)["member"] is None
    client.cookies.clear()
    assert login(client).status_code == 200 and me(client)["member"]["id"] == "minsu01"


def test_member_is_not_an_admin(client):
    signup(client)
    assert me(client)["admin"] is False and client.get("/api/ops").status_code == 401


def test_admin_uses_the_same_login(client):
    signup(client)
    assert login(client, "owner", OWNER).json() == {"admin": True}
    assert me(client) == {"admin": True, "member": None} and client.get("/api/ops").json()["members"] == 1
    login(client)
    assert me(client)["admin"] is False and me(client)["member"]["id"] == "minsu01"


@pytest.mark.parametrize("name", ["abc", "a" * 21, "한글아이디", "min su", "<b>bold", ""])
def test_unusable_ids(client, name):
    response = signup(client, name)
    assert response.status_code == 422 and "아이디" in response.json()["detail"]


@pytest.mark.parametrize("password", ["short7!", "minsu01", "MINSU01minsu01", "12345678", "aaaaaaaaaa", "Password"])
def test_weak_passwords(client, password):
    response = signup(client, password=password)
    assert response.status_code == 422 and "비밀번호" in response.json()["detail"]


def test_signup_needs_consent(client):
    response = signup(client, agree=False)
    assert response.status_code == 422 and "동의" in response.json()["detail"]
    assert me(client)["member"] is None


@pytest.mark.parametrize("name", ["minsu01", "MinSu01", "owner", "Owner", "admin"])
def test_taken_and_reserved_ids(client, name):
    signup(client)
    response = signup(TestClient(server.app), name, "another-pass-9")
    assert response.status_code == 409 and "set-cookie" not in response.headers
    assert login(client).status_code == 200  # 처음 가입한 사람의 비밀번호는 그대로다


def test_id_ignores_letter_case(client):
    signup(client, "MinSu01")
    assert login(client, " minsu01 ").status_code == 200 and login(client, "MINSU01").status_code == 200


@pytest.mark.parametrize("name,password", [("minsu01", "wrong-pass"), ("nobody99", PASSWORD), ("", ""), ("한글", "비밀번호"), ("owner", "wrong")])
def test_wrong_login_does_not_say_which_part_is_wrong(client, name, password):
    signup(client)
    response = login(TestClient(server.app), name, password)
    assert response.status_code == 401 and response.json()["detail"] == "아이디나 비밀번호가 맞지 않습니다."
    assert "set-cookie" not in response.headers


def test_guessing_is_limited_without_locking_out_a_shared_address(client):
    """강의실처럼 여러 사람이 한 주소를 써도 다른 회원까지 막지 않는다."""
    signup(client), signup(client, "jiwoo_02")
    for _ in range(members.TRIES):
        assert login(client, password="wrong-pass").status_code == 401
    assert login(client).status_code == 429
    assert login(client, "jiwoo_02").status_code == 200
    assert login(client, address="2.2.2.2").status_code == 200


def test_trying_many_ids_from_one_address_is_limited(client):
    for i in range(members.ADDRESS_TRIES):
        assert login(client, f"nobody{i}", "wrong-pass").status_code == 401
    assert login(client, "someone", "wrong-pass").status_code == 429


def test_signups_are_limited(client, monkeypatch):
    monkeypatch.setattr(members, "SIGNUPS_PER_HOUR", 2)
    assert [signup(client, f"user{i:03}").status_code for i in range(3)] == [200, 200, 429]
    monkeypatch.setattr(members, "SIGNUPS_PER_DAY", 2)
    assert signup(client, "user009", address="3.3.3.3").status_code == 429


def test_only_hashes_are_stored(client):
    signup(client)
    token = client.cookies[members.COOKIE]
    stored = Path(os.environ["MEMBERS_DB"]).read_bytes()
    assert b"minsu01" in stored
    assert PASSWORD.encode() not in stored and token.encode() not in stored and b"1.1.1.1" not in stored


def test_session_expires(client, monkeypatch):
    signup(client)
    now = members.time.time()
    monkeypatch.setattr(members.time, "time", lambda: now + members.SESSION + 1)
    assert me(client)["member"] is None


def test_new_password_logs_out_other_devices(client):
    signup(client)
    other = TestClient(server.app)
    login(other)
    body = {"password": PASSWORD, "new": "green-hill-77"}
    assert client.post("/api/account/password", json={**body, "password": "wrong-pass"}).status_code == 401
    assert client.post("/api/account/password", json={**body, "new": "short"}).status_code == 422
    assert me(other)["member"]
    assert client.post("/api/account/password", json=body).status_code == 200
    assert me(client)["member"] and me(other)["member"] is None
    assert login(other).status_code == 401 and login(other, password="green-hill-77").status_code == 200


def test_leaving_erases_everything(client):
    signup(client)
    assert client.post("/api/account/delete", json={"password": "wrong-pass"}).status_code == 401
    assert me(client)["member"]
    assert client.post("/api/account/delete", json={"password": PASSWORD}).status_code == 200
    assert me(client)["member"] is None and login(client).status_code == 401
    assert rows("SELECT * FROM members") == [] and rows("SELECT * FROM sessions") == []
    assert b"minsu01" not in Path(os.environ["MEMBERS_DB"]).read_bytes()


@pytest.mark.parametrize("path,body", [("password", {"password": PASSWORD, "new": "green-hill-77"}), ("delete", {"password": PASSWORD})])
def test_account_changes_need_a_login(client, path, body):
    assert client.post(f"/api/account/{path}", json=body).status_code == 401


def test_cookie_stays_inside_this_app(client, monkeypatch):
    monkeypatch.setenv("PUBLIC_PATH", "/lease/")
    served = signup(client).headers["set-cookie"].lower()
    assert "path=/lease/;" in served and "secure" in served and "httponly" in served and "samesite=strict" in served


def test_broken_storage_is_explained_and_review_page_still_opens(client, monkeypatch, tmp_path):
    monkeypatch.setenv("MEMBERS_DB", str(tmp_path))  # 폴더라서 열 수 없다
    response = login(client)
    assert response.status_code == 503 and "잠시 후" in response.json()["detail"]
    assert client.get("/api/me").status_code == 200 and client.get("/").status_code == 200


@pytest.mark.parametrize("path", ["/login", "/signup", "/account"])
def test_pages(client, path):
    response = client.get(path)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-cache"


def test_signup_page_says_what_is_kept(client):
    page = client.get("/signup").text
    for words in ("아이디, 비밀번호", "가입 시각", "탈퇴할 때까지", "동의하지 않아도", "만 14세"):
        assert words in page


def test_review_page_links_to_the_member_pages(client):
    page = client.get("/").text
    assert 'href="login"' in page and 'href="signup"' in page and 'href="account"' in page
    assert "api/admin/login" not in page  # 로그인 화면은 하나만 둔다
