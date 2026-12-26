"""법령 조문 검색: BM25(키워드) + 임베딩(의미) → RRF."""

import json
import re
from pathlib import Path

import numpy as np
from rank_bm25 import BM25Plus

from .config import TOP_K

ARTICLE = re.compile(r"^(제\d+조(?:의\d+)?)\(([^\n]*?)\)(?=\s)", re.MULTILINE)
# 불리한 특약이 무효인지는 이 두 조문으로 판단하므로 모든 조항에 붙인다
ALWAYS = ("주택임대차보호법 제10조", "민법 제652조")


# 계약서와 일상에서 쓰는 말 → 법령에서 쓰는 말. 검색어에만 덧붙이고 모델에는 원래 조항을 준다
TERMS = {
    "월세": "차임", "임대료": "차임", "집주인": "임대인", "세입자": "임차인", "전입신고": "주민등록 대항력",
    "수리": "수선 사용 수익 필요한 상태 유지", "고치": "수선 보존 필요한 상태 유지", "고장": "수선 사용 수익 필요한 상태 유지",
    "올리": "증액", "올린": "증액", "올려": "증액", "인상": "증액", "줄여": "감액 증감", "깎": "감액 증감",
    "밀리": "연체", "연체": "차임연체 해지", "반전세": "월차임 전환 산정률", "월세로 전환": "월차임 전환 산정률",
    "해지": "해지 통지", "실제 거주": "실제 거주 갱신거절 손해배상", "빌려": "전대 임차권 양도",
    "경매": "경매 우선변제 보증금", "세금": "국세 지방세 납세증명서", "체납": "국세 지방세 납세증명서",
    "사망": "승계 상속", "숨진": "사망 승계 상속", "에어컨": "부속물 매수청구",
}


def expand(query: str) -> str:
    extra = dict.fromkeys(legal for word, legal in TERMS.items() if word in query and legal not in query)
    return " ".join([query, *extra])


def load_articles(folder: Path) -> list[dict]:
    """조문 하나를 청크 하나로 만든다. id는 "민법 제640조"처럼 사람이 읽을 수 있는 이름."""
    articles = []
    for path in sorted(folder.glob("*.txt")):
        text = path.read_text(encoding="utf-8")
        matches = list(ARTICLE.finditer(text))
        for i, match in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            articles.append({
                "id": f"{path.stem} {match.group(1)}",
                "title": match.group(2),
                "text": text[match.start():end].strip(),
            })
    return articles


def tokens(text: str) -> list[str]:
    """한글은 형태소 분석기 없이 두 글자씩 겹쳐 자른다."""
    grams = []
    for word in re.findall(r"[가-힣a-z]+|\d+", text.lower()):
        grams += [word[i:i + 2] for i in range(len(word) - 1)] or [word]
    return grams


def rrf_fuse(rankings: list[list[int]], k: int = 60) -> list[int]:
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, key in enumerate(ranking, 1):
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=lambda key: (-scores[key], key))


class LawIndex:
    def __init__(self, articles: list[dict], vectors, embed):
        """embed: 문장 목록 → 벡터 목록"""
        self.articles = {a["id"]: a for a in articles}
        self.ids = list(self.articles)
        self.vectors = np.asarray(vectors, dtype=np.float32)
        self.vectors /= np.linalg.norm(self.vectors, axis=1, keepdims=True)
        self.bm25 = BM25Plus([tokens(a["text"]) for a in articles])
        self.embed = embed

    @classmethod
    def load(cls, path: Path, embed) -> "LawIndex":
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(data["articles"], data["vectors"], embed)

    def search(self, queries: list[str], top_k: int = TOP_K, pool: int = 10) -> list[list[str]]:
        """질의마다 관련 조문 id 목록. 임베딩은 한 번에 요청한다."""
        if not queries:
            return []
        queries = [expand(q) for q in queries]
        query_vectors = np.asarray(self.embed(queries), dtype=np.float32)
        results = []
        for query, vector in zip(queries, query_vectors, strict=True):
            semantic = np.argsort(-(self.vectors @ vector), kind="stable")[:pool].tolist()
            scores = self.bm25.get_scores(tokens(query))
            keyword = np.argsort(-scores, kind="stable")[:pool].tolist()
            fused = [self.ids[i] for i in rrf_fuse([keyword, semantic])]
            results.append([i for i in fused if i not in ALWAYS][:top_k])
        return results
