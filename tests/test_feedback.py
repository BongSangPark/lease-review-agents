import io
import json
import urllib.error

import pytest
from fastapi.testclient import TestClient

import api.index as server
from agents import feedback

client = TestClient(server.app)


@pytest.fixture(autouse=True)
def telegram(monkeypatch):
    """텔레그램 대신 보낸 내용을 모은다."""
    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1:secret")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    monkeypatch.delenv("MAIL_ADDRESS", raising=False)
    monkeypatch.delenv("MAIL_PASSWORD", raising=False)
    monkeypatch.setattr(feedback, "_recent", [])

    def urlopen(request, timeout):
        sent.append((request.full_url, json.loads(request.data)))
        return io.BytesIO(b'{"ok":true}')
    monkeypatch.setattr(feedback.urllib.request, "urlopen", urlopen)
    return sent


@pytest.fixture
def mailbox(monkeypatch):
    """네이버 메일 서버 대신 보낸 메일을 모은다."""
    sent = []

    class Smtp:
        def __init__(self, host, port, timeout):
            assert (host, port) == ("smtp.naver.com", 465)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def login(self, user, password):
            assert (user, password) == ("owner@naver.com", "mail-secret")

        def send_message(self, message):
            sent.append(message)
    monkeypatch.setenv("MAIL_ADDRESS", "owner@naver.com")
    monkeypatch.setenv("MAIL_PASSWORD", "mail-secret")
    monkeypatch.setattr(feedback.smtplib, "SMTP_SSL", Smtp)
    return sent


def post(text="결과를 인쇄하고 싶어요", contact="", ip="1.1.1.1"):
    return client.post("/api/feedback", json={"text": text, "contact": contact}, headers={"x-real-ip": ip})


def test_message_reaches_the_owner(telegram):
    assert post("  결과를 인쇄하고 싶어요 ", " me@example.test ").json() == {"ok": True}
    (url, body), = telegram
    assert url == "https://api.telegram.org/bot1:secret/sendMessage" and body["chat_id"] == 42
    lines = body["text"].split("\n")
    # 휴대폰 알림은 앞부분만 보여 주므로 내용이 첫 줄에 있어야 한다
    assert lines[:3] == ["📮 계약서 문의: 결과를 인쇄하고 싶어요", "", "연락처: me@example.test"]
    assert "1.1.1.1" not in body["text"]


def test_contact_is_optional(telegram):
    assert post().status_code == 200 and "연락처: 적지 않음" in telegram[0][1]["text"]


@pytest.mark.parametrize("text,contact", [("    짧음    ", ""), ("가" * 1001, ""), ("결과를 인쇄하고 싶어요", "a" * 101)])
def test_bad_input_is_explained(telegram, text, contact):
    response = post(text, contact)
    assert response.status_code == 422 and isinstance(response.json()["detail"], str) and not telegram


def test_one_address_and_one_day_are_limited(telegram, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(feedback.time, "time", lambda: now[0])
    assert [post().status_code for _ in range(6)] == [200] * 5 + [429]
    assert post(ip="2.2.2.2").status_code == 200
    now[0] += 601
    assert post().status_code == 200
    assert [post(ip=f"3.3.3.{i}").status_code for i in range(44)] == [200] * 43 + [429]
    now[0] += 86401
    assert post().status_code == 200


@pytest.mark.parametrize("error", [TimeoutError("1:secret"), urllib.error.HTTPError("https://x/bot1:secret", 401, "no", {}, None)])
def test_failure_is_told_and_hides_the_token(monkeypatch, caplog, error):
    def broken(*args, **kwargs):
        raise error
    monkeypatch.setattr(feedback.urllib.request, "urlopen", broken)
    response = post()
    assert response.status_code == 502 and "보내지 못했습니다" in response.json()["detail"]
    assert "secret" not in response.text + caplog.text and "인쇄" not in caplog.text


def test_closed_without_telegram_settings(monkeypatch, telegram):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    assert post().status_code == 503 and not telegram


def test_mail_goes_only_to_the_owner(telegram, mailbox):
    assert post("결과를 인쇄하고\n싶어요", "visitor@example.test").status_code == 200
    message, = mailbox
    assert message["To"] == message["From"] == "owner@naver.com" and not message["Cc"] and not message["Bcc"]
    assert message["Reply-To"] == "visitor@example.test"
    assert message["Subject"] == "[계약서 문의] 결과를 인쇄하고 싶어요"
    assert "결과를 인쇄하고\n싶어요" in message.get_content() and "연락처: visitor@example.test" in message.get_content()
    assert len(telegram) == 1


@pytest.mark.parametrize("contact", ["", "010-0000-0000", "a@b.test, c@d.test", "a@b.test\nBcc: c@d.test"])
def test_other_contacts_are_not_used_as_an_address(mailbox, contact):
    assert post(contact=contact).status_code == 200
    assert mailbox[0]["Reply-To"] is None and mailbox[0]["Bcc"] is None


def test_one_working_channel_is_enough(monkeypatch, caplog, telegram, mailbox):
    def broken(*args, **kwargs):
        raise OSError("mail-secret 1:secret")
    with monkeypatch.context() as patch:
        patch.setattr(feedback.smtplib, "SMTP_SSL", broken)
        assert post().status_code == 200 and len(telegram) == 1
    with monkeypatch.context() as patch:
        patch.setattr(feedback.urllib.request, "urlopen", broken)
        assert post().status_code == 200 and len(mailbox) == 1
    monkeypatch.setattr(feedback.smtplib, "SMTP_SSL", broken)
    monkeypatch.setattr(feedback.urllib.request, "urlopen", broken)
    response = post()
    assert response.status_code == 502 and "secret" not in response.text + caplog.text
    assert "mail failed: OSError" in caplog.text and "telegram failed: OSError" in caplog.text


def test_mail_alone_is_enough_to_open(monkeypatch, telegram, mailbox):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    assert post().status_code == 200 and len(mailbox) == 1 and not telegram
