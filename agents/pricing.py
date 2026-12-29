"""모델 호출 비용(달러). 단가를 모르면 0이 아니라 None으로 알린다."""

# 100만 토큰당 (입력, 캐시에서 읽은 입력, 출력). 2026-12-29 각 회사 가격표 확인
PRICES = {
    "gpt-6.1-terra": (1.00, 0.05, 5.00),
    "claude-opus-5-6": (4.00, 0.20, 20.00),
}


def cost(call: dict) -> float | None:
    """call의 input에는 캐시에서 읽은 토큰(cached)도 들어 있다."""
    if call["model"] not in PRICES:
        return None
    fresh, cached, output = PRICES[call["model"]]
    hit = call.get("cached", 0)
    return ((call["input"] - hit) * fresh + hit * cached + call["output"] * output) / 1_000_000
