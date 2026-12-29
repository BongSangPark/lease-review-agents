import json
import threading

import pytest
from fastapi.testclient import TestClient

import api.index as server
from agents import lawcheck

LAW = "주택임대차보호법"
OURS = [{"id": f"{LAW} 제4조", "title": "기간", "text": "제4조(기간) ① 기간은 2년으로 본다. <개정 2020. 1. 1.>\n1. 예외ㆍ단서"},
        {"id": f"{LAW} 제6조의3", "title": "갱신", "text": "제6조의3(갱신) 한 번 갱신한다."}]


class Office:
    """법제처 MCP 서버 흉내."""

    def __init__(self):
        self.texts = {"제4조": {"본문": "제4조(기간)", "항": [{"내용": "① 기간은 2년으로  본다.", "호": [{"내용": "1. 예외·단서", "목": []}]}]},
                      "제6조의3": {"본문": "제6조의3(갱신) 한 번 갱신한다.", "항": []}}
        self.listed = [{"조문": "제4조"}, {"조문": "제5조", "삭제": True}, {"조문": "제6조의3"}, {"조문": "제20조"}]
        self.upcoming, self.planned, self.calls = [], [], []

    def __call__(self, tool, **given):
        self.calls.append(tool)
        if tool == "get_law_info":
            return {"현행_시행본": {"시행일자": "20260102", "공포번호": "21065"}, "시행예정": self.upcoming}
        if tool == "get_article_list":
            return {"조문수": len(self.listed), "조문목록": self.listed[given["offset"]:given["offset"] + given["limit"]]}
        if tool == "get_upcoming_changes":
            return {"대비": {"변경조문": self.planned}}
        name = f"제{given['no']}조" + (f"의{given['branch']}" if given.get("branch") else "")
        return self.texts.get(name, {"결과": "없음"})


@pytest.fixture
def office():
    return Office()


def test_same_text_is_same_whatever_the_marks_and_spacing(office):
    result = lawcheck.compare(OURS, office)
    assert (result["total"], result["changed"], result["removed"], result["added"], result["upcoming"]) == (2, [], [], [], [])
    assert result["laws"] == [{"name": LAW, "effective": "2026-01-02", "number": "21065"}]


def test_changed_removed_and_new_articles_are_told_apart(office):
    office.texts["제4조"]["항"][0]["내용"] = "① 기간은 3년으로 본다."
    office.listed.remove({"조문": "제6조의3"})
    office.listed.append({"조문": "제7조의3"})
    result = lawcheck.compare(OURS, office)
    assert result["changed"] == [f"{LAW} 제4조"] and result["removed"] == [f"{LAW} 제6조의3"]
    assert result["added"] == [f"{LAW} 제7조의3"]  # 제20조는 일부러 뺀 위원회 조문이다


def test_article_marked_deleted_counts_as_removed(office):
    office.texts["제4조"] = {"본문": "제4조 삭제 <2027. 1. 1.>", "항": []}
    office.listed[0] = {"조문": "제4조", "삭제": True}
    result = lawcheck.compare(OURS, office)
    assert result["removed"] == [f"{LAW} 제4조"] and result["changed"] == []


def test_upcoming_change_names_only_our_articles(office):
    office.upcoming = [{"시행일자": "20280301", "mst": "9", "ef_yd": "20280301"}]
    office.planned = [{"구분": "개정", "조문": "제4조(기간)"}, {"구분": "개정", "조문": "제20조(위원회)"}, {"구분": "신설", "조문": "제7조의3(새 조문)"}]
    assert lawcheck.compare(OURS, office)["upcoming"] == [
        {"law": LAW, "date": "2028-03-01", "articles": [f"{LAW} 제4조", f"{LAW} 제7조의3"]}]


def test_long_law_is_listed_page_by_page(office):
    office.listed = [{"조문": f"제{n}조", "삭제": True} for n in range(100, 330)] + office.listed
    lawcheck.compare(OURS, office)
    assert office.calls.count("get_article_list") == 3


def test_strange_answer_is_a_failure_not_a_change(office):
    office.texts["제4조"] = {"안내": "점검 중"}
    with pytest.raises(lawcheck.LawError):
        lawcheck.compare(OURS, office)


def test_failure_keeps_the_last_good_result(office):
    assert lawcheck.load() is None
    good = lawcheck.run(OURS, office)
    assert good["total"] == 2 and good["error"] == "" and lawcheck.load() == good

    def down(tool, **given):
        raise TimeoutError("비밀")
    bad = lawcheck.run(OURS, down)
    assert bad["at"] == good["at"] and bad["total"] == 2 and bad["error"] == "TimeoutError"
    assert lawcheck.load() == bad


def test_first_failure_is_recorded_too():
    def down(tool, **given):
        raise OSError
    state = lawcheck.run(OURS, down)
    assert state["at"] is None and state["error"] == "OSError"


def test_next_check_is_a_day_later_or_an_hour_after_a_failure(office):
    assert lawcheck.wait_seconds(None, OURS, 1000) == 0
    state = {**lawcheck.run(OURS, office), "at": 1000, "tried": 1000}
    assert lawcheck.wait_seconds(state, OURS, 1000 + 3600) == 23 * 3600
    assert lawcheck.wait_seconds(state, OURS, 1000 + 90000) == 0
    assert lawcheck.wait_seconds({**state, "error": "OSError", "tried": 2000}, OURS, 2000) == 3600
    assert lawcheck.wait_seconds(state, OURS[:1], 1001) == 0  # 앱의 조문을 바꾸면 바로 다시 본다


def test_two_checks_do_not_run_at_once(office):
    entered, go = threading.Event(), threading.Event()

    def slow(tool, **given):
        entered.set()
        go.wait(5)
        return office(tool, **given)
    first = threading.Thread(target=lawcheck.run, args=(OURS, slow))
    first.start()
    entered.wait(5)
    with pytest.raises(lawcheck.Busy):
        lawcheck.run(OURS, office)
    go.set()
    first.join()


def test_broken_file_is_treated_as_never_checked():
    lawcheck._path().write_text("{", encoding="utf-8")
    assert lawcheck.load() is None


def test_real_articles_are_all_covered():
    for article in lawcheck.articles():
        assert lawcheck.covered(article["id"]), article["id"]


client = TestClient(server.app)


def test_only_the_admin_can_check(monkeypatch):
    monkeypatch.setattr(lawcheck, "run", lambda *a: pytest.fail("확인하면 안 됩니다"))
    assert client.post("/api/ops/laws").status_code == 401


def test_admin_checks_and_sees_the_result(monkeypatch, office):
    monkeypatch.setattr(server.admin, "valid", lambda token: True)
    assert client.get("/api/ops").json()["law_check"] is None
    monkeypatch.setattr(lawcheck, "articles", lambda: OURS)
    monkeypatch.setattr(lawcheck, "connect", lambda: office)
    assert client.post("/api/ops/laws").json()["total"] == 2
    assert client.get("/api/ops").json()["law_check"]["total"] == 2

    def busy(*a):
        raise lawcheck.Busy
    monkeypatch.setattr(lawcheck, "run", busy)
    assert client.post("/api/ops/laws").status_code == 409


def test_answers_in_both_transport_forms():
    body = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps({"가": 1})}]}}
    plain = json.dumps(body)
    assert lawcheck.parse(plain) == lawcheck.parse(f"event: message\ndata: {plain}\n\n") == body["result"]
    with pytest.raises(lawcheck.LawError):
        lawcheck.parse('{"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"x"}}')
    with pytest.raises(lawcheck.LawError):
        lawcheck.parse("<html>점검 중</html>")
