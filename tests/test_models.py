from types import SimpleNamespace as Obj

import pytest

from agents.models import ModelError, _inputs, _run


class Chain:
    def __init__(self, *answers):
        self.answers = list(answers)

    def invoke(self, inputs):
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


REFUSED = {"raw": Obj(usage_metadata={"input_tokens": 10, "output_tokens": 2}, response_metadata={"stop_reason": "refusal"}),
           "parsed": None, "parsing_error": None}


def spent(chain, kind):
    with pytest.raises(kind) as caught:
        _run(chain, {}, "m")
    return [(u["input"], u["cached"], u["output"]) for u in caught.value.usage]


def test_refused_twice():
    assert spent(Chain(REFUSED, REFUSED), ModelError) == [(10, 0, 2)] * 2


def test_first_answer_is_counted_when_the_retry_times_out():
    assert spent(Chain(REFUSED, TimeoutError()), TimeoutError) == [(10, 0, 2)]


def test_answer_cut_off_by_openai_is_counted():
    class LengthFinishReasonError(Exception):
        completion = Obj(usage=Obj(prompt_tokens=50, completion_tokens=9, prompt_tokens_details=Obj(cached_tokens=20)))
    assert spent(Chain(LengthFinishReasonError()), LengthFinishReasonError) == [(50, 20, 9)]


def test_whole_contract_is_shown_once_and_only_when_needed():
    task = {"id": "c2", "text": "전항의 비용", "evidence": ["민법 제1조"]}
    articles = {"민법 제1조": {"text": "본문"}}
    assert "참고" not in _inputs([task], articles, False)["clauses"]
    whole = {**task, "contract": ["1 첫째", "2 전항의 비용"]}
    text = _inputs([whole, {**whole, "id": "c3"}], articles, False)["clauses"]
    assert text.count("1 첫째\n2 전항의 비용") == 1 and text.index("1 첫째") < text.index('<조항 id="c2">')
