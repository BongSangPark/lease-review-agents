"""AI 신뢰도 화면의 문구가 시험 기록과 어긋나지 않는지 확인한다."""

import copy
import json
import re
import shutil
import subprocess

import pytest

import api.index as server

PAGE = (server.ROOT / "public" / "index.html").read_text(encoding="utf-8")
RECORD = json.loads((server.ROOT / "data" / "eval_result.json").read_text(encoding="utf-8"))


def show(record):
    node = shutil.which("node")
    if not node:
        pytest.skip("node가 없습니다")
    code = re.search(r"// <신뢰도>\n(.*?)// </신뢰도>", PAGE, re.S)[1]
    script = f"const esc = s => String(s ?? '');\n{code}\nconsole.log(trust({json.dumps(record)}));"
    out = subprocess.run([node, "-"], input=script, capture_output=True, encoding="utf-8", check=True).stdout
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", out))


def test_page_says_what_was_measured():
    s, text = RECORD["summary"], show(RECORD)
    agreed, right = s["final_pass"], s["final"]["accuracy"]
    assert f"{agreed['total']}개 중 {agreed['hits']}개" in text and f"{right['total']}개 중 {right['hits']}개" in text
    assert "법제처" in text and "OpenAI" in text and "Claude" in text and "확인 필요" in text


def test_limits_are_always_shown():
    text = show(RECORD)
    for words in ("같은 답을 내도 틀릴 수 있습니다", "가상 계약서", "법률가의 검수를 받지 않았습니다", "서명 전에"):
        assert words in text


def test_a_shared_mistake_is_not_hidden():
    wrong = [r for r in RECORD["rows"] if r["final"] != r["expected"]]
    assert len(wrong) == 1 and f"둘 다 '{wrong[0]['final']}'로 봤지만 정답은 '{wrong[0]['expected']}'" in show(RECORD)


def test_disagreements_lower_the_number():
    record = copy.deepcopy(RECORD)
    record["rows"][0]["final"] = "판단 보류"
    record["summary"]["final_pass"]["hits"] = 23
    record["summary"]["final"]["accuracy"]["hits"] = 22
    text = show(record)
    assert "24개 중 23개" in text and "24개 중 22개" in text and "모두" not in text.split("꼭 알아 두세요")[0]


def test_tab_name_and_details():
    assert ">AI 신뢰도</button>" in PAGE and ">평가 결과</button>" not in PAGE and "자세한 시험 기록" in PAGE
