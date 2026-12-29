"""배포해도 되는 버전인지 확인한다. 모델을 호출하지 않는다."""

import hashlib
import json

from .config import CLAUDE_MODEL, DATA, EMBED_MODEL, MAX_ATTEMPTS, OPENAI_MODEL, ROOT, TOP_K
from .scoring import summarize

MIN_ACCURACY = 0.9        # 24개 중 22개. 보류는 오답으로 센다
MIN_ILLEGAL_RECALL = 0.9  # 위법 11개 중 10개
# 바꾸면 판정이 달라질 수 있는 파일. 주석만 고쳐도 다시 평가해야 한다
JUDGING = ("agents/models.py", "agents/graph.py", "agents/retrieval.py", "agents/contract.py",
           "data/index.json", "data/samples/samples.json")


def fingerprint() -> str:
    """평가한 코드와 배포할 코드가 같은지 비교하는 값."""
    total = hashlib.sha256(f"{EMBED_MODEL} {MAX_ATTEMPTS} {TOP_K}".encode())
    for name in JUDGING:
        body = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
        total.update(f"\n{name} {hashlib.sha256(body).hexdigest()}".encode())
    return total.hexdigest()[:16]


def load() -> dict:
    return json.loads((DATA / "eval_result.json").read_text(encoding="utf-8"))


def evaluated_models() -> tuple[str, str]:
    result = load()
    return result["openai_model"], result["claude_model"]


def problems(result: dict) -> list[str]:
    """배포하면 안 되는 이유. 문제가 없으면 빈 목록."""
    found = []
    if (result["openai_model"], result["claude_model"]) != (OPENAI_MODEL, CLAUDE_MODEL):
        found.append("평가한 모델과 지금 설정한 모델이 다릅니다. scripts/run_eval.py로 다시 평가하세요.")
    if result.get("fingerprint") != fingerprint():
        found.append("평가한 뒤에 판정과 관련된 파일이 바뀌었습니다. scripts/run_eval.py로 다시 평가하세요.")
    final = summarize(result["rows"], [])["final"]
    for name, key, least in (("정확도", "accuracy", MIN_ACCURACY), ("위법 재현율", "illegal_recall", MIN_ILLEGAL_RECALL)):
        score = final[key]
        if not score["total"] or score["hits"] / score["total"] < least:
            found.append(f"{name}가 기준보다 낮습니다: {score['hits']}/{score['total']} (기준 {least:.0%})".replace("재현율가", "재현율이"))
    if missed := sum(r["expected"] == "위법" and r["final"] == "적정" for r in result["rows"]):
        found.append(f"위법 조항 {missed}개를 적정으로 판정했습니다.")
    return found


def version() -> str:
    """배포할 때 넣어 둔 커밋 번호. 로컬에서는 빈 문자열."""
    path = ROOT / "VERSION"
    return path.read_text(encoding="utf-8").strip() if path.is_file() else ""
