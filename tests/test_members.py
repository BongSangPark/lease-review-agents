"""회원가입, 로그인, 비밀번호 변경, 탈퇴."""

import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api.index as server
from agents import admin, members

PASSWORD = "blue-river-42"
EMAIL = "minsu@example.com"
OWNER = "correct horse battery"
OWNER_HASH = admin.hash_password(OWNER)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setenv("ADMIN_ID", "owner")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", OWNER_HASH)
    monkeypatch.delenv("PUBLIC_PATH", raising=False)
    monkeypatch.delitem(server.app.dependency_overrides, server.signed_in)
    members._tries.clear()
    members._codes.clear()
    members._mails.clear()
    admin._failed.clear()


@pytest.fixture
def client():
    return TestClient(server.app)


def signup(client, name="minsu01", password=PASSWORD, agree=True, address="1.1.1.1", email=EMAIL, adult=True):
    return client.post("/api/signup", json={"id": name, "email": email, "password": password, "agree": agree, "adult": adult}, headers={"x-real-ip": address})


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


def test_signup_needs_the_age(client):
    response = signup(client, adult=False)
    assert response.status_code == 422 and "만 14세" in response.json()["detail"]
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
    left = Path(os.environ["MEMBERS_DB"]).read_bytes()
    assert b"minsu01" not in left and EMAIL.encode() not in left


@pytest.mark.parametrize("path,body", [("password", {"password": PASSWORD, "new": "green-hill-77"}), ("delete", {"password": PASSWORD})])
def test_account_changes_need_a_login(client, path, body):
    assert client.post(f"/api/account/{path}", json=body).status_code == 401


def test_cookie_stays_inside_this_app(client, monkeypatch):
    monkeypatch.setenv("PUBLIC_PATH", "/lease/")
    served = signup(client).headers["set-cookie"].lower()
    assert "path=/lease/;" in served and "secure" in served and "httponly" in served and "samesite=strict" in served


def test_broken_storage_is_explained_and_login_page_still_opens(client, monkeypatch, tmp_path):
    monkeypatch.setenv("MEMBERS_DB", str(tmp_path))  # 폴더라서 열 수 없다
    response = login(client)
    assert response.status_code == 503 and "잠시 후" in response.json()["detail"]
    assert client.get("/api/me").status_code == 200 and client.get("/login").status_code == 200


@pytest.mark.parametrize("path", ["/login", "/signup", "/account", "/forgot"])
def test_pages(client, path):
    response = client.get(path)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-cache"


def test_signup_page_says_what_is_kept(client):
    page = client.get("/signup").text
    for words in ("아이디, 메일 주소, 비밀번호", "가입 시각", "탈퇴할 때까지", "동의하지 않을 수", "만 14세", "메일은 비밀번호 찾을 때 필요합니다"):
        assert words in page


def test_review_page_links_to_the_account(client):
    signup(client)
    page = client.get("/").text
    assert 'href="account"' in page and "api/admin/login" not in page  # 로그인 화면은 하나만 둔다


def test_visitors_always_land_on_the_login_page(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "login"  # 상대 주소라 /lease/ 아래에서도 맞다
    assert response.headers["cache-control"] == "no-cache"
    signup(client)
    assert client.get("/", follow_redirects=False).status_code == 200
    client.post("/api/logout")
    assert client.get("/", follow_redirects=False).status_code == 303
    login(client, "owner", OWNER)
    assert client.get("/", follow_redirects=False).status_code == 200


@pytest.mark.parametrize("method,path", [("GET", "samples"), ("GET", "recorded/jeonse"), ("GET", "eval"), ("POST", "review"), ("POST", "extract")])
def test_nothing_is_open_without_a_login(client, monkeypatch, method, path):
    """화면만 막으면 주소를 직접 불러 우회할 수 있다."""
    monkeypatch.setenv("FREE_REVIEW", "1")
    body = {"text": "1. 임대차 기간은 2년으로 한다.", "files": []}
    response = client.request(method, f"/api/{path}", json=body if method == "POST" else None)
    assert response.status_code == 401 and response.json()["detail"] == "로그인해 주세요."
    client.cookies.set(members.COOKIE, "forged")
    assert client.request(method, f"/api/{path}", json=body if method == "POST" else None).status_code == 401
    client.cookies.clear()
    signup(client)
    if method == "GET":
        assert client.get(f"/api/{path}").status_code == 200


def test_installed_app_does_not_store_the_login_page_as_the_app(client):
    worker = client.get("/sw.js").text
    files = worker.split("const FILES")[1].split(";")[0]
    assert '"./"' not in files and "api/" not in files  # 로그인 전에 설치하면 로그인 화면이나 401이 저장된다
    assert "redirected" in worker


@pytest.mark.parametrize("email", ["", "minsu", "minsu@", "a@b", "a b@example.com", "a@example.com\nBcc: x@example.com", "x" * 100 + "@example.com"])
def test_signup_needs_a_usable_email(client, email):
    response = signup(client, email=email)
    assert response.status_code == 422 and "메일" in response.json()["detail"]


def test_account_shows_the_email(client):
    signup(client, email=" Minsu@Example.com ")
    assert me(client)["member"]["email"] == "minsu@example.com"


def test_members_file_made_before_emails_still_opens(client):
    with closing(sqlite3.connect(os.environ["MEMBERS_DB"])) as db, db:
        db.execute("CREATE TABLE members (id TEXT PRIMARY KEY, password TEXT NOT NULL, joined REAL NOT NULL)")
        db.execute("INSERT INTO members VALUES ('early_01', ?, 1)", (admin.hash_password(PASSWORD),))
    assert login(client, "early_01").status_code == 200 and me(client)["member"]["email"] == ""
    assert signup(client).status_code == 200


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setenv("MAIL_ADDRESS", "sender@example.com")
    monkeypatch.setenv("MAIL_PASSWORD", "secret")
    monkeypatch.setattr(members.feedback, "deliver", sent.append)
    return sent


def ask(client, name="minsu01", email=EMAIL, address="1.1.1.1"):
    return client.post("/api/forgot", json={"id": name, "email": email}, headers={"x-real-ip": address})


def reset(client, code, name="minsu01", new="green-hill-77"):
    return client.post("/api/reset", json={"id": name, "code": code, "new": new}, headers={"x-real-ip": "1.1.1.1"})


def code_in(message):
    return re.search(r"\b\d{6}\b", message.get_content())[0]


def test_forgotten_password_is_replaced_with_a_mailed_code(client, outbox):
    signup(client)
    other = TestClient(server.app)
    assert ask(other).status_code == 200
    assert outbox[0]["To"] == EMAIL and "minsu01" in outbox[0].get_content()
    code = code_in(outbox[0])
    assert reset(other, code).status_code == 200
    assert me(other)["member"]["id"] == "minsu01" and me(client)["member"] is None  # 다른 기기는 로그아웃
    fresh = TestClient(server.app)
    assert login(fresh).status_code == 401 and login(fresh, password="green-hill-77").status_code == 200
    assert reset(fresh, code).status_code == 422  # 한 번만 쓸 수 있다


@pytest.mark.parametrize("name,email", [("nobody99", EMAIL), ("minsu01", "other@example.com"), ("owner", EMAIL)])
def test_asking_does_not_say_whether_the_account_exists(client, outbox, name, email):
    signup(client)
    assert ask(client, name, email).json() == ask(client).json()
    assert len(outbox) == 1


def test_member_without_an_email_cannot_be_taken_over(client, outbox):
    test_members_file_made_before_emails_still_opens(client)
    ask(client, "early_01", "")
    assert outbox == []


def test_code_stops_after_wrong_guesses(client, outbox):
    signup(client), ask(client)
    code = code_in(outbox[0])
    wrong = "000000" if code != "000000" else "111111"
    assert [reset(client, wrong).status_code for _ in range(members.TRIES)] == [422] * members.TRIES
    assert reset(client, code).status_code == 422


def test_code_expires(client, outbox, monkeypatch):
    signup(client), ask(client)
    now = members.time.time()
    monkeypatch.setattr(members.time, "time", lambda: now + members.WINDOW + 1)
    assert reset(client, code_in(outbox[0])).status_code == 422


def test_weak_new_password_does_not_use_up_the_code(client, outbox):
    signup(client), ask(client)
    assert "비밀번호" in reset(client, code_in(outbox[0]), new="short").json()["detail"]
    assert reset(client, code_in(outbox[0])).status_code == 200


def test_mails_are_limited(client, outbox):
    signup(client)
    codes = [ask(client, address=f"9.9.9.{i}").status_code for i in range(members.MAILS_PER_INBOX + 1)]
    assert codes == [200] * members.MAILS_PER_INBOX + [429] and len(outbox) == members.MAILS_PER_INBOX


def test_mail_not_set_up_or_failing(client, monkeypatch, caplog):
    signup(client)
    monkeypatch.delenv("MAIL_ADDRESS", raising=False)
    assert ask(client).status_code == 503
    monkeypatch.setenv("MAIL_ADDRESS", "sender@example.com")
    monkeypatch.setenv("MAIL_PASSWORD", "secret")

    def broken(_):
        raise OSError(EMAIL)
    monkeypatch.setattr(members.feedback, "deliver", broken)
    assert ask(client).status_code == 200
    assert EMAIL not in caplog.text and "OSError" in caplog.text
