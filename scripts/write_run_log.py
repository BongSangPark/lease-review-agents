"""실행 로그를 demo/logs에 남긴다. 가상 계약서만 쓴다.

python scripts/write_run_log.py samples   # 저장된 평가 실행 기록을 로그로 옮긴다 (모델 호출 없음)
python scripts/write_run_log.py upload    # 스캔 PDF를 읽고 실시간으로 검토한다 (모델 요금)
"""

import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agents.config import DATA  # noqa: E402

LOGS = ROOT / "demo" / "logs"


def lines_for(event: dict, labels: dict) -> list[str]:
    """그래프 이벤트 하나를 사람이 읽을 로그 줄로 바꾼다."""
    node, out = event["node"], []
    for call in event.get("usage", []):
        out.append(f"모델 {call['model']} {call['seconds']}초, 입력 {call['input']:,} / 출력 {call['output']:,} 토큰")
    if node == "split":
        labels.update({c["id"]: c["label"] for c in event["clauses"]})
        out += [f"조항 {c['label']}: {c['text']}" for c in event["clauses"]]
    elif node == "retrieve":
        out += [f"조항 {labels[i]} 근거: {', '.join(found)}" for i, found in event["evidence"].items()]
    elif node == "review" and event.get("drafts"):
        waiting = [i for i in event["drafts"] if labels.get(f"passed:{i}") is None]
        out += [f"조항 {labels[i]} 초안: {(event['drafts'][i] or {}).get('verdict', '결과 없음')}" for i in waiting]
    elif node == "evaluate":
        for h in event.get("history", []):
            check = h["check"]
            if check["passed"]:
                labels[f"passed:{h['clause_id']}"] = "1"
            out.append(f"조항 {labels[h['clause_id']]} {h['attempt']}회차 {'통과' if check['passed'] else '미통과'}"
                       f" ({check['by']}): {check['feedback']}")
            if not check["passed"] and check.get("search_query"):
                out.append(f"조항 {labels[h['clause_id']]} 다시 검색: {check['search_query']}")
    elif node == "report":
        for r in event["report"]:
            cited = ", ".join(c["id"] for c in r["citations"]) or "없음"
            out.append(f"조항 {r['label']} 최종: {r['verdict']} (시도 {r['attempts']}회, 인용 {cited})")
    if event.get("error"):
        out.append(f"오류: {event['error']}")
    return [f"[{node}] {line}" for line in out] + [f"[{node}] 다음 단계: {event['next']}"]


def samples() -> None:
    rows = ["# 샘플 계약서 3부 검토 로그", "# 평가 때 저장한 실제 실행 기록(data/recorded)을 옮긴 것. 시각은 시작부터 지난 초"]
    for name in ("jeonse", "wolse", "renewal"):
        record = json.loads((DATA / "recorded" / f"{name}.json").read_text(encoding="utf-8"))
        rows += ["", f"=== {name} ({record['date']} 실행) ==="]
        labels: dict = {}
        for event in record["events"]:
            rows += [f"+{event['at']:5.1f}s {line}" for line in lines_for(event, labels)]
    (LOGS / "02-sample-review.log").write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")


def upload() -> None:
    from agents import documents
    from agents.graph import stream_events
    from agents.service import get_graph

    def add(line: str) -> None:
        rows.append(f"{datetime.now():%Y-%m-%d %H:%M:%S} {line}")

    rows = ["# 파일 올리기부터 결과까지 실시간 실행 로그", "# 입력: tests/files/scan.pdf (가상 계약서를 스캔한 것처럼 만든 PDF)"]
    data = (ROOT / "tests" / "files" / "scan.pdf").read_bytes()
    began = time.perf_counter()
    add(f"[extract] 파일 {len(data):,}바이트 읽기 시작")
    read = documents.read_contract([("application/pdf", data)])
    by = "OpenAI가 글자를 옮겨 적음" if read["by"] == "model" else "서버에서 추출"
    add(f"[extract] 조항 {read['clauses']}개, {len(read['text'])}자 ({by}, {time.perf_counter() - began:.1f}초)")
    started, labels, calls = time.perf_counter(), {}, 0
    for event in stream_events(get_graph(), read["text"]):
        calls += len(event.get("usage", []))
        for line in lines_for(event, labels):
            add(line)
    add(f"[done] 검토 {time.perf_counter() - started:.1f}초, 작성·평가 모델 호출 {calls}회")
    (LOGS / "03-upload-live.log").write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    LOGS.mkdir(parents=True, exist_ok=True)
    {"samples": samples, "upload": upload}[sys.argv[1]]()
