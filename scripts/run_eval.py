"""샘플 계약서 3부를 실제 모델로 동시에 검토하고 정답셋과 비교한다. API 요금이 든다.

결과: data/eval_result.json(지표), data/recorded/<id>.json(화면에서 재생할 실행 기록)
"""

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agents.config import CLAUDE_MODEL, DATA, OPENAI_MODEL  # noqa: E402
from agents.graph import stream_events  # noqa: E402
from agents.scoring import clause_rows, summarize  # noqa: E402
from agents.service import contract_text, new_graph  # noqa: E402


def run(sample):
    started = time.perf_counter()
    events = []
    for event in stream_events(graph, contract_text(sample)):
        events.append({**event, "at": round(time.perf_counter() - started, 1)})
        print(f"{sample['id']:8} {events[-1]['at']:6.1f}s {event['node']} → {event['next']} {event.get('error', '')}", flush=True)
    return events


samples = json.loads((DATA / "samples" / "samples.json").read_text(encoding="utf-8"))
graph = new_graph()
with ThreadPoolExecutor(len(samples)) as pool:
    runs = list(pool.map(run, samples))

rows = [row for sample, events in zip(samples, runs) for row in clause_rows(sample, events)]
usage = [u for events in runs for e in events for u in e.get("usage", [])]
result = {
    "date": date.today().isoformat(), "openai_model": OPENAI_MODEL, "claude_model": CLAUDE_MODEL,
    "seconds": {s["id"]: events[-1]["at"] for s, events in zip(samples, runs)},
    "summary": summarize(rows, usage), "rows": rows,
}
if any(e.get("error") for events in runs for e in events):
    sys.exit("모델 오류가 있어 결과를 저장하지 않았습니다.")
(DATA / "recorded").mkdir(exist_ok=True)
for sample, events in zip(samples, runs):
    recorded = {"id": sample["id"], "date": result["date"], "events": events}
    (DATA / "recorded" / f"{sample['id']}.json").write_text(json.dumps(recorded, ensure_ascii=False), encoding="utf-8")
(DATA / "eval_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(result["summary"], ensure_ascii=False, indent=1))
for r in rows:
    if not r["expected"] == r["draft"] == r["final"] or r["attempts"] > 1:
        print(r["sample"], r["clause"], "정답", r["expected"], "| 초안", r["draft"], "| 최종", r["final"], "|", r["attempts"], "회 |", r["text"][:40])
