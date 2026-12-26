"""국가법령정보센터 본문 화면의 텍스트에서 필요한 조문만 골라 data/laws/ 에 저장한다.

사용법: python scripts/prepare_laws.py <원문 폴더>
원문 폴더에는 <법령명>.raw.txt (화면 전체 텍스트)가 있어야 한다.
"""

import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "laws"
ARTICLE = re.compile(r"^제(\d+)조(?:의(\d+))?\(")

# 계약 조항 검토와 무관한 위원회 조직·조정 절차 조문은 뺀다
SOURCES = {
    "주택임대차보호법": ("주택임대차보호법", lambda n: n <= 13 or n == 30),
    "주택임대차보호법시행령": ("주택임대차보호법 시행령", lambda n: 8 <= n <= 11),
    "민법": ("민법", lambda n: 618 <= n <= 654),
}
NOTE = re.compile(r"\s*<(?:개정|신설)[^>]*>|^\[(?:전문개정|본조신설|제목개정|제\d+조)[^\n]*\]\s*$", re.MULTILINE)


def extract(raw: str, title: str, keep) -> tuple[str, int]:
    version = re.search(r"\[시행[^\n]*\]", raw).group(0)
    # 부칙에도 "제1조(시행일)"가 있으므로 본칙까지만 본다
    main = re.split(r"\n\s*부\s+칙\s*<", raw)[0]
    articles, current, seen = [], None, set()
    for line in main.split("\n"):
        if match := ARTICLE.match(line):
            key = (int(match.group(1)), int(match.group(2) or 0))
            current = [line] if keep(key[0]) and key not in seen else None
            if current is not None:
                seen.add(key)
                articles.append(current)
        elif re.match(r"^\s*제\d+(?:절|관|장)\s|^제\d+조(?:의\d+)?(?:\s|$)", line):
            current = None  # 절 제목, 제목 없는 조문(삭제·이동)
        elif current is not None and line.strip():
            current.append(line.strip())
    body = "\n\n".join(NOTE.sub("", "\n".join(a)).strip() for a in articles)
    body = re.sub(r"\n{3,}", "\n\n", body)
    head = f"{title} {version}\n출처: 국가법령정보센터 (https://www.law.go.kr/법령/{title.replace(' ', '')})\n\n"
    return head + body + "\n", len(articles)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (title, keep) in SOURCES.items():
        text, count = extract((Path(sys.argv[1]) / f"{name}.raw.txt").read_text(encoding="utf-8"), title, keep)
        (OUT / f"{title}.txt").write_text(text, encoding="utf-8")
        print(title, count, "조문", len(text), "자")
