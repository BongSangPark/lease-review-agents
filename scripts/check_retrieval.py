"""검색만 따로 잰다. 개발 질의는 용어 사전을 만들 때 참고했고, 검증 질의는 사전을 고정한 뒤에 썼다."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agents import retrieval  # noqa: E402
from agents.config import DATA  # noqa: E402
from agents.models import embedder  # noqa: E402

index = retrieval.LawIndex.load(DATA / "index.json", embedder())
expand = retrieval.expand
samples = json.loads((DATA / "samples" / "samples.json").read_text(encoding="utf-8"))
sets = {
    "정답셋": [c for s in samples for c in s["clauses"] if c["articles"]],
    "개발 질의": json.loads((DATA / "samples" / "retrieval_dev.json").read_text(encoding="utf-8")),
    "검증 질의": json.loads((DATA / "samples" / "retrieval_holdout.json").read_text(encoding="utf-8")),
}
for name, items in sets.items():
    for label, function in (("용어 보강 전", lambda q: q), ("용어 보강 후", expand)):
        retrieval.expand = function
        found = index.search([i["text"] for i in items])
        pairs = [(a in f, i["text"], a, f) for i, f in zip(items, found) for a in i["articles"]]
        print(f"{name} {label}: {sum(p[0] for p in pairs)}/{len(pairs)}")
        if function is expand:
            for hit, text, article, got in pairs:
                if not hit:
                    print("   놓침:", article, "|", text[:36], "|", got)
