"""실제 모델을 연결한 그래프를 한 번만 만든다."""

from functools import lru_cache

from .config import DATA
from .graph import build_graph
from .models import ClaudeEvaluator, OpenAIReviewer, embedder
from .retrieval import LawIndex


@lru_cache(maxsize=1)
def get_graph():
    return build_graph(LawIndex.load(DATA / "index.json", embedder()), OpenAIReviewer(), ClaudeEvaluator())


def contract_text(sample: dict) -> str:
    return "\n".join(f"{i}. {c['text']}" for i, c in enumerate(sample["clauses"], 1))
