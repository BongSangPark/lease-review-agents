"""data/laws 의 조문을 임베딩해 data/index.json 에 저장한다."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agents.config import DATA, EMBED_MODEL  # noqa: E402
from agents.models import embedder  # noqa: E402
from agents.retrieval import load_articles  # noqa: E402

articles = load_articles(DATA / "laws")
vectors = embedder()([f"{a['id']} {a['text']}" for a in articles])
payload = {"model": EMBED_MODEL, "articles": articles, "vectors": [[round(x, 5) for x in v] for v in vectors]}
(DATA / "index.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
print(len(articles), "조문 저장")
