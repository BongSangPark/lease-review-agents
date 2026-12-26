"""계약서를 조항 단위로 나누고 개인정보를 가린다. LLM을 쓰지 않는 규칙 기반 단계."""

import re

MAX_CHARS = 6000
MAX_CLAUSES = 20

_ARTICLE = re.compile(r"^\s*(제\s*\d+\s*조(?:의\s*\d+)?)\s*")
# "1. ", "2) ", "③ " — 뒤에 숫자가 바로 오면 날짜(2026. 12. 26.)이므로 제외, 번호는 두 자리까지
NUMBER = re.compile(r"^\s*(?:(\d{1,2})\s*[.)]\s*(?!\d)|([①-⑳])\s*)")
SPECIAL = re.compile(r"^\s*[\[<【(]?\s*특약\s*(?:사항|조건)?\s*[\]>】)]?\s*:?\s*$")

_PII = [
    (re.compile(r"(?<!\d)\d{6}\s*-\s*[1-8]\d{6}(?!\d)"), "[주민번호]"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[이메일]"),
    (re.compile(r"(?<!\d)0\d{1,2}[-.\s]\d{3,4}[-.\s]\d{4}(?!\d)|(?<!\d)01\d\d{7,8}(?!\d)"), "[전화번호]"),
    # 2026-12-26 같은 날짜는 계좌번호로 보지 않는다
    (re.compile(r"(?<![\d-])(?!\d{4}-\d{1,2}-\d{1,2}(?!\d))\d{2,6}-\d{2,6}-\d{2,8}(?:-\d{1,6})?(?![\d-])"), "[계좌번호]"),
]


class ContractError(ValueError):
    """사용자에게 그대로 보여 줄 수 있는 입력 오류."""


def mask_pii(text: str) -> str:
    for pattern, label in _PII:
        text = pattern.sub(label, text)
    return text


def split_clauses(text: str) -> list[dict]:
    """[{"id": "c1", "label": "제1조", "text": "..."}] 형태로 돌려준다."""
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise ContractError("계약서 내용을 입력해 주세요.")
    if len(text) > MAX_CHARS:
        raise ContractError(f"계약서는 {MAX_CHARS:,}자까지 검토할 수 있습니다.")
    found = find_clauses(text)
    if not found:
        raise ContractError("검토할 조항을 찾지 못했습니다. 조항 내용을 입력해 주세요.")
    if len(found) > MAX_CLAUSES:
        raise ContractError(f"한 번에 {MAX_CLAUSES}개 조항까지 검토할 수 있습니다. 나눠서 입력해 주세요.")
    return [{"id": f"c{i}", **clause} for i, clause in enumerate(found, 1)]


def find_clauses(text: str) -> list[dict]:
    """개인정보를 가리고 조항을 찾는다. 개수와 길이는 제한하지 않는다."""
    lines = [line for line in mask_pii(text).split("\n") if line.strip()]
    has_articles = any(_ARTICLE.match(line) for line in lines)
    has_numbers = any(NUMBER.match(line) for line in lines)

    found: list[dict] = []
    in_special = False
    for line in lines:
        if SPECIAL.match(line):
            in_special = True
            continue
        label, body = _heading(line, has_articles, in_special)
        if label:
            found.append({"label": label, "text": body})
        elif not has_articles and not has_numbers:
            found.append({"label": str(len(found) + 1), "text": line.strip()})
        elif found:
            found[-1]["text"] = f"{found[-1]['text']}\n{line.strip()}".strip()
        # 첫 조항 앞의 제목·당사자 표시는 버린다

    return [clause for clause in found if clause["text"]]


def _heading(line: str, has_articles: bool, in_special: bool) -> tuple[str | None, str]:
    if match := _ARTICLE.match(line):
        return re.sub(r"\s", "", match.group(1)), line[match.end():].strip()
    # 조문 안의 "1. 2." 호는 조항으로 나누지 않는다. 특약사항 아래의 번호는 별도 조항이다.
    if (match := NUMBER.match(line)) and (in_special or not has_articles):
        number = match.group(1) or str(ord(match.group(2)) - ord("①") + 1)
        label = f"특약 {number}" if has_articles else number
        return label, line[match.end():].strip()
    return None, line
