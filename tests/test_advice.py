"""두 AI가 합의하지 못한 조항에서 사용자에게 결론과 할 일을 알려 주는 화면."""

import json
import re
import shutil
import subprocess

import pytest

import api.index as server

PAGE = (server.ROOT / "public" / "index.html").read_text(encoding="utf-8")
RISK = "문제가 있는 조항으로 보세요"
UNKNOWN = "안전하다는 뜻이 아닙니다"


def turn(draft="주의", feedback="", by="Claude", correct=False):
    return {"draft": {"verdict": draft, "reason": "전입신고가 늦어집니다.", "suggestion": "바로 전입신고를 할 수 있다."} if draft else None,
            "check": {"by": by, "feedback": feedback, "verdict_correct": correct, "passed": False}}


def advise(*turns):
    node = shutil.which("node")
    if not node:
        pytest.skip("node가 없습니다")
    code = re.search(r"// <조언>\n(.*?)// </조언>", PAGE, re.S)[1]
    script = f"const esc = s => String(s ?? '');\n{code}\nconsole.log(JSON.stringify(advice({json.dumps(turns)}, '작성 모델 오류')));"
    out = subprocess.run([node, "-"], input=script, capture_output=True, encoding="utf-8", check=True)
    return json.loads(out.stdout)


@pytest.mark.parametrize("feedback", [
    "판정을 위법으로 고쳐야 합니다. 제10조", "판정을 '위법'으로 바꾸고, 이유에", "판정은 '주의'가 아니라 '위법'이 맞습니다."])
def test_two_warnings_are_treated_as_the_stricter_one(feedback):
    text = advise(turn(feedback=feedback))
    assert RISK in text and "OpenAI는 '주의', Claude는 '위법'" in text and UNKNOWN not in text


def test_same_verdict_with_a_disputed_explanation():
    text = advise(turn("위법", "이유의 설명이 조문에 없습니다.", correct=True))
    assert RISK in text and "두 AI 모두 '위법'" in text


@pytest.mark.parametrize("history", [
    [turn("적정", "판정을 '위법'으로 고쳐야 합니다.")], [turn("주의", "판정을 '적정'으로 고쳐야 합니다.")],
    [turn("주의", "이유가 조문과 맞지 않습니다.")], [turn("위법", "판정을 위법으로 본 근거가 없습니다.")]])
def test_unclear_results_never_sound_safe_or_certain(history):
    text = advise(*history)
    assert UNKNOWN in text and RISK not in text and "서명하지 마세요" in text


def test_only_the_last_round_counts():
    assert UNKNOWN in advise(turn("주의", "판정을 위법으로 고쳐야 합니다."), turn("적정", "판정을 '주의'로 고쳐야 합니다."))


def test_user_is_told_what_to_do_and_not_what_the_models_told_each_other():
    text = advise(turn(feedback="판정을 위법으로 고쳐야 합니다. 초안은 인용에 제10조를 추가하세요."))
    for words in ("서명하지 마세요", "공인중개사", "132", "전입신고가 늦어집니다.", "바로 전입신고를 할 수 있다."):
        assert words in text
    assert "초안은" not in text and "추가하세요" not in text


@pytest.mark.parametrize("history", [[], [turn(None, "작성 결과가 없습니다.", by="규칙")], [turn("위법", "평가 모델 오류", by="규칙")]])
def test_a_failed_review_asks_to_try_again(history):
    text = advise(*history)
    assert "다시 검토" in text and RISK not in text and UNKNOWN in text


def test_old_wording_is_gone():
    assert "두 모델이 합의하지 못했습니다" not in PAGE


def test_summary_shows_each_verdict_as_a_label():
    node = shutil.which("node")
    if not node:
        pytest.skip("node가 없습니다")
    icon = re.search(r"^const ICON = .*$", PAGE, re.M)[0]
    chip = re.search(r"^const chip = .*$", PAGE, re.M)[0]
    done = re.search(r"^function done\(\)\{.*?^\}", PAGE, re.S | re.M)[0]
    rows = [{"verdict": v} for v in ("위법", "위법", "적정", "판단 보류")]
    script = f"const esc = s => String(s ?? '');\n{icon}\n{chip}\nconst view = {{report: {json.dumps(rows)}}};\n{done}\nconsole.log(done());"
    out = subprocess.run([node, "-"], input=script, capture_output=True, encoding="utf-8", check=True).stdout
    assert re.sub(r"<[^>]+>", "", out).startswith("검토 완료")
    assert out.count('class="chip') == 3 and "위법 2" in out and "적정 1" in out and "확인 필요 1" in out and "판단 보류" not in out
