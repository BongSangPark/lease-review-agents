import pytest

from agents.contract import ContractError, mask_pii, split_clauses


def test_splits_article_headings():
    text = "주택 임대차 계약서\n제1조(보증금) 보증금은 1억원으로 한다.\n제2조(기간) 기간은 2년으로 한다.\n단, 합의로 연장할 수 있다."
    clauses = split_clauses(text)
    assert [c["id"] for c in clauses] == ["c1", "c2"]
    assert clauses[0]["label"] == "제1조"
    assert "합의로 연장" in clauses[1]["text"]
    assert "주택 임대차 계약서" not in clauses[0]["text"]


def test_splits_numbered_special_terms():
    clauses = split_clauses("1. 반려동물을 기르지 않는다.\n2) 전입신고를 하지 않는다.\n③ 월세는 매월 5일에 낸다.")
    assert [c["label"] for c in clauses] == ["1", "2", "3"]
    assert clauses[1]["text"] == "전입신고를 하지 않는다."


def test_articles_and_special_terms_in_one_contract():
    text = "제1조(기간) 2년으로 한다.\n제2조(차임) 월 50만원.\n[특약사항]\n1. 반려동물 금지\n2. 흡연 금지"
    assert [c["label"] for c in split_clauses(text)] == ["제1조", "제2조", "특약 1", "특약 2"]


def test_numbered_items_inside_an_article_stay_in_it():
    text = "제1조(해지) 다음의 경우 해지한다.\n1. 연체\n2. 무단 전대\n제2조(기간) 2년"
    clauses = split_clauses(text)
    assert [c["label"] for c in clauses] == ["제1조", "제2조"]
    assert "무단 전대" in clauses[0]["text"]


def test_amounts_and_dates_do_not_start_a_clause():
    clauses = split_clauses("1. 계약 시작일은\n2026. 12. 26.로 한다.\n2. 월세는\n50만원으로 한다.")
    assert [c["label"] for c in clauses] == ["1", "2"]


def test_plain_lines_become_clauses():
    assert len(split_clauses("임차인은 전입신고를 하지 않는다.\n\n임차인은 갱신을 요구하지 않는다.")) == 2


@pytest.mark.parametrize("raw,kept", [
    ("임차인 900101-1234567", "임차인 [주민번호]"),
    ("연락처 010-1234-5678", "연락처 [전화번호]"),
    ("연락처 02-123-4567", "연락처 [전화번호]"),
    ("국민은행 123456-01-234567 입금", "국민은행 [계좌번호] 입금"),
    ("메일 a.b@example.com", "메일 [이메일]"),
])
def test_masks_personal_data(raw, kept):
    assert mask_pii(raw) == kept


def test_masking_keeps_amounts_and_dates():
    text = "보증금 100,000,000원, 2026-12-26부터 2028-12-25까지, 월 500,000원"
    assert mask_pii(text) == text


def test_split_masks_clause_text():
    assert "010-1234-5678" not in split_clauses("1. 임대인 연락처 010-1234-5678")[0]["text"]


@pytest.mark.parametrize("text,message", [
    ("   ", "입력"),
    ("가" * 6001, "6,000자"),
    ("\n".join(f"{i}. 조항 내용" for i in range(1, 22)), "20개"),
])
def test_rejects_bad_input(text, message):
    with pytest.raises(ContractError, match=message):
        split_clauses(text)
