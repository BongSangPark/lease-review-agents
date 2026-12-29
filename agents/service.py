"""실제 모델을 연결한 그래프를 한 번만 만든다."""

from functools import lru_cache

from .cache import Cache
from .config import DATA
from .graph import build_graph
from .models import CRITERIA, ClaudeEvaluator, OpenAIReviewer, embedder
from .retrieval import LawIndex


def new_graph(cache: Cache | None = None):
    """평가와 실행 로그는 매번 모델을 불러야 하므로 캐시 없이 쓴다."""
    return build_graph(LawIndex.load(DATA / "index.json", embedder()), OpenAIReviewer(), ClaudeEvaluator(), cache=cache)


@lru_cache(maxsize=1)
def get_graph():
    """서비스가 쓰는 그래프. 통과한 판정을 24시간 동안 다시 쓴다."""
    return new_graph(Cache(CRITERIA))


def contract_text(sample: dict) -> str:
    return "\n".join(f"{i}. {c['text']}" for i, c in enumerate(sample["clauses"], 1))
