import base64
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api.index as server
from agents import documents, metrics
from agents.contract import split_clauses

client = TestClient(server.app)
transcribe = documents.transcribe
FILES = Path(__file__).parent / "files"
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 50


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setenv("DEMO_CODE", "open")
    monkeypatch.setattr(documents, "transcribe", lambda files, usage: pytest.fail("모델을 호출하면 안 됩니다"))


def send(*files, code="open"):
    body = json.dumps({"files": [base64.b64encode(f).decode() for f in files]})
    return client.post("/api/extract", content=body, headers={"x-demo-code": code})


def test_tidy_keeps_only_clauses_and_rejoins_wrapped_lines():
    text = """부동산 임대차 계약서
1. 부동산의 표시
임대인 홍길동 서울시 종로구 1
제1조(목적) 임차인은 주택임대차보호법
제6조에 따라 계약을
갱신할 수 있다.
- 1 -
제2조(기간) 기간은 2년으로 한다.
① 연장할 수 있다.
[특약사항]
1. 반려동물을 기르지 않는다. 문의 010-1234-5678
본 계약을 증명하기 위하여 서명한다.
임대인 홍길동 (인)"""
    tidy = documents.tidy(text)
    assert "홍길동" not in tidy and "010-1234" not in tidy
    assert [c["label"] for c in split_clauses(tidy)] == ["제1조", "제2조", "특약 1"]
    assert "주택임대차보호법 제6조에 따라 계약을 갱신할" in tidy
    assert "\n① 연장" in tidy


def test_tidy_with_numbered_clauses_only():
    assert documents.tidy("계약서\n1. 첫째 조항이\n이어진다.\n2. 둘째") == "1. 첫째 조항이 이어진다.\n2. 둘째"


def test_text_pdf_is_read_without_a_model():
    data = send((FILES / "contract.pdf").read_bytes()).json()
    assert data["by"] == "pdf" and data["clauses"] == 7
    assert "계약갱신요구권" in data["text"] and "김가상" not in data["text"]


def test_scanned_pdf_and_photos_go_to_the_model(monkeypatch):
    seen = []
    monkeypatch.setattr(documents, "transcribe", lambda files, usage: seen.append(files) or "1. 전입신고를 하지 않는다.")
    for files in ([(FILES / "scan.pdf").read_bytes()], [JPEG, JPEG]):
        data = send(*files).json()
        assert data == {"text": "1. 전입신고를 하지 않는다.", "clauses": 1, "by": "model"}
    assert [[kind for kind, _ in files] for files in seen] == [["application/pdf"], ["image/jpeg"] * 2]


@pytest.mark.parametrize("given", ["", "wrong", "%ED%95%9C"])
def test_upload_needs_the_code(given):
    assert send(JPEG, code=given).status_code == 403


@pytest.mark.parametrize("files", [
    [], [b"hello"], [b"%PDF-1.7 broken"], [JPEG] * 6, [JPEG, b"%PDF-1.7"], [b"\xff\xd8\xff" + b"0" * documents.MAX_BYTES],
])
def test_bad_files_are_explained(files):
    response = send(*files)
    assert response.status_code in (413, 422) and isinstance(response.json()["detail"], str)


@pytest.mark.parametrize("body", ["", "[]", '{"files": "x"}', '{"files": [1]}', '{"files": ["###"]}'])
def test_malformed_body_is_422(body):
    assert client.post("/api/extract", content=body, headers={"x-demo-code": "open"}).status_code == 422


def test_unreadable_photo_and_model_failure(monkeypatch):
    monkeypatch.setattr(documents, "transcribe", lambda files, usage: "")
    assert send(JPEG).status_code == 422

    def broken(files, usage):
        raise RuntimeError("비밀 계약 내용")
    monkeypatch.setattr(documents, "transcribe", broken)
    response = send(JPEG)
    assert response.status_code == 502 and "비밀" not in response.text
    monkeypatch.setattr(documents, "transcribe", lambda files, usage: "1. 조항")
    assert send(JPEG).status_code == 200  # 실패 뒤에도 잠금이 풀린다


CALL = {"model": "gpt-6.1-terra", "input": 1000, "cached": 0, "output": 200, "seconds": 1.5}  # $0.002


@pytest.mark.parametrize("text,status,outcome,clauses", [("1. 비밀 조항", 200, "정상", 1), ("", 422, "입력 오류", 0)])
def test_reading_a_photo_is_recorded_even_when_no_clause_is_found(monkeypatch, metrics_db, text, status, outcome, clauses):
    monkeypatch.setattr(documents, "transcribe", lambda files, usage: usage.append(CALL) or text)
    assert send(JPEG).status_code == status
    data = metrics.summary(1)
    assert (data["runs"], data["reviews"], data["errors"]) == (1, 0, 0)
    assert data["cost"] == pytest.approx(0.002)
    last = data["recent"][0]
    assert (last["kind"], last["outcome"], last["clauses"]) == ("파일 읽기", outcome, clauses)
    assert "비밀".encode() not in metrics_db.read_bytes()


def test_transcribe_reports_its_tokens(monkeypatch):
    class Raw:
        usage_metadata = {"input_tokens": 900, "output_tokens": 80, "input_token_details": {"cache_read": 100}}

    class Model:
        def __init__(self, **kwargs): pass
        def with_structured_output(self, *args, include_raw, **kwargs):
            assert include_raw
            return self
        def invoke(self, messages):
            return {"raw": Raw(), "parsed": documents.Transcript(text="1. 조항"), "parsing_error": None}
    monkeypatch.setattr(documents, "ChatOpenAI", Model)
    usage = []
    assert transcribe([("image/jpeg", JPEG)], usage) == "1. 조항"
    assert [(u["input"], u["cached"], u["output"]) for u in usage] == [(900, 100, 80)]
