import pytest

from agents.pricing import cost


@pytest.mark.parametrize("call,expected", [
    ({"model": "gpt-6.1-terra", "input": 21911, "cached": 0, "output": 3657}, 0.040196),
    ({"model": "claude-opus-5-6", "input": 41501, "cached": 0, "output": 5877}, 0.283544),
    ({"model": "gpt-6.1-terra", "input": 1_000_000, "cached": 1_000_000, "output": 0}, 0.05),
    ({"model": "gpt-6.1-terra", "input": 1_000_000, "output": 0}, 1.0),  # cached가 없던 때의 기록
])
def test_cost_in_dollars(call, expected):
    assert cost(call) == pytest.approx(expected)


def test_unknown_model_is_not_free():
    assert cost({"model": "new-model", "input": 10, "output": 10}) is None
