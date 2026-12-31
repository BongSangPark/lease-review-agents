import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api.index as server
from agents import members, metrics

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def client(monkeypatch):
    """처리방침은 로그인하지 않은 사람도 볼 수 있어야 한다."""
    monkeypatch.setitem(server.app.dependency_overrides, server.signed_in, lambda: False)
    monkeypatch.setenv("PRIVACY_OFFICER", "대표 홍길동")
    monkeypatch.setenv("PRIVACY_CONTACT", "02-000-0000")
    return TestClient(server.app)


def test_anyone_can_read_the_policy(client):
    response = client.get("/privacy")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-cache"
    assert response.headers["content-type"].startswith("text/html")
    assert "대표 홍길동" in response.text and "02-000-0000" in response.text and "{{" not in response.text


def test_policy_without_an_officer_points_to_the_inquiry_form(client, monkeypatch):
    monkeypatch.delenv("PRIVACY_OFFICER")
    monkeypatch.setenv("PRIVACY_CONTACT", "")
    page = client.get("/privacy").text
    assert "{{" not in page and "운영자" in page and "문의/개선" in page


def test_officer_is_shown_as_text(client, monkeypatch):
    monkeypatch.setenv("PRIVACY_OFFICER", "<b>이름</b>")
    assert "&lt;b&gt;이름&lt;/b&gt;" in client.get("/privacy").text


def test_policy_covers_what_the_law_lists(client):
    """개인정보 보호법 제30조 제1항과 시행령 제31조 제1항."""
    headings = " ".join(re.findall(r"<h2>(.*?)</h2>", client.get("/privacy").text))
    for topic in ("목적", "항목", "기간", "지우는", "제3자", "맡기는", "해외", "권리", "쿠키", "안전", "책임자"):
        assert topic in headings, topic


def test_policy_says_where_contracts_go(client):
    """개인정보 보호법 제28조의8 제2항."""
    page = client.get("/privacy").text.split("해외로 보내는 정보</h2>", 1)[1].split("<h2>", 1)[0]
    assert "거부하는 방법" in page
    for company in ("OpenAI OpCo, LLC", "Anthropic PBC", "Telegram Messenger Inc."):
        part = page.split(company, 1)[1].split("</dl>", 1)[0]
        assert all(f"<dt>{item}" in part for item in ("보내는 항목", "나라", "시기와 방법", "이용 목적", "보관 기간"))


def test_periods_match_what_the_server_does(client):
    page = client.get("/privacy").text
    assert f"{members.SESSION // 86400}일" in page
    assert f"{server.VISIT_SECONDS // 60}분" in page
    assert f"{metrics.KEEP_DAYS}일" in page


def test_the_phone_number_is_not_in_the_public_source():
    text = (ROOT / "public" / "privacy.html").read_text(encoding="utf-8")
    assert not re.search(r"01\d-?\d{3,4}-?\d{4}", text) and "{{연락처}}" in text


@pytest.mark.parametrize("page", ["member.html", "index.html"])
def test_every_page_links_to_the_policy(page):
    assert 'href="privacy"' in (ROOT / "public" / page).read_text(encoding="utf-8")


def test_age_and_consent_are_asked_separately(client):
    form = client.get("/signup").text.split('data-to="api/signup"', 1)[1].split("</form>", 1)[0]
    boxes = [label for label in re.findall(r"<label.*?</label>", form, re.S) if 'name="a' in label and "checkbox" in label]
    adult, agree = (next(b for b in boxes if f'name="{n}"' in b) for n in ("adult", "agree"))
    assert "만 14세" in adult and "동의" not in adult and "동의" in agree and "14세" not in agree
    assert "required" in adult and "required" in agree


def test_inquiry_says_how_long_it_is_kept():
    dialog = (ROOT / "public" / "index.html").read_text(encoding="utf-8").split('<dialog id="feedback"', 1)[1].split("</dialog>", 1)[0]
    assert "1년" in dialog and 'href="privacy"' in dialog


def test_web_server_does_not_log_addresses():
    """화면에서 접속 주소를 저장하지 않는다고 알린다."""
    blocks = re.findall(r"location [^{]*\{[^}]*\}", (ROOT / "deploy" / "nginx-location.conf").read_text(encoding="utf-8"))
    assert len(blocks) == 2 and all("access_log off;" in block for block in blocks)
