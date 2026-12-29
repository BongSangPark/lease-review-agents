"""샘플 계약서 3부를 실제 모델로 동시에 검토하고 정답셋과 비교한다. API 요금이 든다.

첫 검토로 정확도를 재고, 같은 계약서와 한 조항만 고친 계약서를 이어서 검토해 다시 쓴 판정이 줄인 비용과 시간을 잰다.
결과: data/eval_result.json. --record를 붙이면 화면에서 재생하는 예시(data/recorded/<id>.json)도 이번 실행으로 바꾼다.
"""

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agents import release  # noqa: E402
from agents.cache import Cache  # noqa: E402
from agents.config import CLAUDE_MODEL, DATA, OPENAI_MODEL  # noqa: E402
from agents.graph import stream_events  # noqa: E402
from agents.models import CRITERIA  # noqa: E402
from agents.pricing import cost  # noqa: E402
from agents.scoring import clause_rows, summarize  # noqa: E402
from agents.service import contract_text, new_graph  # noqa: E402


def run(name, text):
    started = time.perf_counter()
    events = []
    for event in stream_events(graph, text):
        events.append({**event, "at": round(time.perf_counter() - started, 1)})
        print(f"{name:8} {events[-1]['at']:6.1f}s {event['node']} → {event['next']} {event.get('error', '')}", flush=True)
    return events


def run_all(texts):
    with ThreadPoolExecutor(len(samples)) as pool:
        return list(pool.map(run, [s["id"] for s in samples], texts))


def spent(runs):
    """계약서마다 걸린 시간, 비용, 다시 쓴 판정 수. 모델 회사가 해 주는 입력 할인은 때에 따라 달라 빼고 계산한다."""
    return {s["id"]: {
        "seconds": events[-1]["at"], "reused": sum(len(e.get("reused", [])) for e in events),
        "cost": round(sum(cost({**u, "cached": 0}) for e in events for u in e.get("usage", [])), 4),
    } for s, events in zip(samples, runs)}


samples = json.loads((DATA / "samples" / "samples.json").read_text(encoding="utf-8"))
graph = new_graph(Cache(CRITERIA))  # 처음에는 비어 있으므로 첫 검토는 모두 모델이 새로 판정한다
texts = [contract_text(s) for s in samples]
runs = run_all(texts)
if any(e.get("reused") for events in runs for e in events):
    sys.exit("첫 검토에서 저장된 판정을 썼습니다. 정확도를 믿을 수 없어 결과를 저장하지 않았습니다.")
again = run_all(texts)
edited = run_all([text.replace("\n2. ", "\n2. 서로 확인한 내용으로, ", 1) for text in texts])

rows = [row for sample, events in zip(samples, runs) for row in clause_rows(sample, events)]
usage = [u for events in runs for e in events for u in e.get("usage", [])]
result = {
    "date": date.today().isoformat(), "openai_model": OPENAI_MODEL, "claude_model": CLAUDE_MODEL,
    "seconds": {s["id"]: events[-1]["at"] for s, events in zip(samples, runs)},
    "fingerprint": release.fingerprint(),
    "spent": {"first": spent(runs), "again": spent(again), "edited": spent(edited)},
    "summary": summarize(rows, usage), "rows": rows,
}
if any(e.get("error") for events in [*runs, *again, *edited] for e in events):
    sys.exit("모델 오류가 있어 결과를 저장하지 않았습니다.")
for sample, events in zip(samples, runs) if "--record" in sys.argv else ():
    recorded = {"id": sample["id"], "date": result["date"], "events": events}
    (DATA / "recorded" / f"{sample['id']}.json").write_text(json.dumps(recorded, ensure_ascii=False), encoding="utf-8")
(DATA / "eval_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps({"spent": result["spent"], **result["summary"]}, ensure_ascii=False, indent=1))
print("배포 기준:", release.problems(result) or "통과")
for r in rows:
    if not r["expected"] == r["draft"] == r["final"] or r["attempts"] > 1:
        print(r["sample"], r["clause"], "정답", r["expected"], "| 초안", r["draft"], "| 최종", r["final"], "|", r["attempts"], "회 |", r["text"][:40])
