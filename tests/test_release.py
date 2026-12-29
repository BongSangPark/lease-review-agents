import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api.index as server
from agents import release

ROOT = Path(__file__).resolve().parent.parent
client = TestClient(server.app)


def row(expected, final):
    return {"sample": "s", "clause": "1", "text": "조항", "expected": expected, "expected_articles": [], "final": final,
            "final_citations": [], "draft": final, "draft_citations": [], "retrieved": [], "attempts": 1, "first_passed": True}


@pytest.fixture
def good():
    rows = [row("위법", "위법") for _ in range(10)] + [row("위법", "판단 보류")] + [row("적정", "적정") for _ in range(13)]
    return {"openai_model": release.OPENAI_MODEL, "claude_model": release.CLAUDE_MODEL,
            "fingerprint": release.fingerprint(), "rows": rows}


def test_good_result_may_be_deployed(good):
    assert release.problems(good) == []


def test_low_accuracy_is_stopped(good):
    for r in good["rows"][-3:]:
        r["final"] = "판단 보류"
    assert len(release.problems(good)) == 1 and "정확도" in release.problems(good)[0]


def test_missed_illegal_clauses_are_stopped(good):
    good["rows"][0]["final"] = "판단 보류"
    assert len(release.problems(good)) == 1 and "위법 재현율" in release.problems(good)[0]


def test_one_illegal_clause_called_fine_is_enough_to_stop(good):
    good["rows"][10]["final"] = "적정"  # 정확도와 재현율은 그대로다
    assert len(release.problems(good)) == 1 and "적정으로" in release.problems(good)[0]


def test_result_of_other_code_or_models_is_stopped(good):
    assert "다시 평가" in release.problems({**good, "fingerprint": "old"})[0]
    assert "다시 평가" in release.problems({k: v for k, v in good.items() if k != "fingerprint"})[0]
    assert "모델" in release.problems({**good, "claude_model": "other"})[0]


def test_empty_result_is_stopped(good):
    assert release.problems({**good, "rows": []})


def test_fingerprint_follows_judging_files_but_not_line_endings(monkeypatch, tmp_path):
    for name in release.JUDGING:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes((ROOT / name).read_bytes().replace(b"\r\n", b"\n"))
    monkeypatch.setattr(release, "ROOT", tmp_path)
    before = release.fingerprint()
    target = tmp_path / release.JUDGING[0]
    target.write_bytes(target.read_bytes().replace(b"\n", b"\r\n"))
    assert release.fingerprint() == before
    target.write_bytes(target.read_bytes() + b"# changed\n")
    assert release.fingerprint() != before


# 서버가 스스로 하는 상태 확인

def test_health_tells_which_version_is_running(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "get_graph", lambda: object())
    monkeypatch.setattr(release, "evaluated_models", lambda: (release.OPENAI_MODEL, release.CLAUDE_MODEL))
    assert client.get("/api/health").json() == {"ok": True, "version": ""}
    monkeypatch.setattr(server, "VERSION", "abc123")
    # 새 버전의 파일로 바뀐 뒤에도, 아직 꺼지지 않은 옛 서버는 옛 버전이라고 답해야 한다
    monkeypatch.setattr(release, "ROOT", tmp_path)
    (tmp_path / "VERSION").write_text("new\n")
    assert release.version() == "new"
    assert client.get("/api/health").json() == {"ok": True, "version": "abc123"}


def test_health_fails_without_leaking_the_reason(monkeypatch):
    def broken():
        raise RuntimeError("sk-secret")
    monkeypatch.setattr(server, "get_graph", broken)
    response = client.get("/api/health")
    assert response.status_code == 503 and "secret" not in response.text


def test_health_fails_when_the_server_uses_a_model_that_was_not_evaluated(monkeypatch):
    monkeypatch.setattr(server, "get_graph", lambda: object())
    monkeypatch.setattr(release, "evaluated_models", lambda: ("other", release.CLAUDE_MODEL))
    assert client.get("/api/health").status_code == 503


# 서버에서 버전을 바꾸는 스크립트. 설치 과정만 가짜로 바꿔 실제로 실행한다

BASH = shutil.which("bash", path=os.pathsep.join([r"C:\Program Files\Git\bin", os.environ["PATH"]]))
INSTALL = 'echo "$(cat VERSION)" >> ../installed\n'


def pack(tmp_path, version, install):
    source = tmp_path / f"source-{version}"
    (source / "deploy").mkdir(parents=True)
    (source / "api").mkdir()
    (source / "api" / "index.py").write_text("")
    (source / "VERSION").write_text(version + "\n", newline="\n")
    (source / "deploy" / "install.sh").write_text(install, newline="\n")
    return source


def switch(tmp_path, source, damage=False):
    archive = tmp_path / "new.tgz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(source, arcname=".")
    if damage:
        archive.write_bytes(archive.read_bytes()[:40])
    return subprocess.run([BASH, (ROOT / "deploy" / "release.sh").as_posix(), "new.tgz", "home"], cwd=tmp_path,
                          capture_output=True, text=True, encoding="utf-8")


@pytest.fixture
def home(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    shutil.copytree(pack(tmp_path, "old", INSTALL), home / "app")
    return home


pytestmark_bash = pytest.mark.skipif(BASH is None, reason="bash가 없음")


@pytestmark_bash
def test_new_version_replaces_the_old_one_and_the_old_one_is_kept(tmp_path, home):
    result = switch(tmp_path, pack(tmp_path, "new", INSTALL))
    assert result.returncode == 0, result.stderr
    assert (home / "app" / "VERSION").read_text().strip() == "new"
    assert [p.read_text().strip() for p in home.glob("releases/*/VERSION")] == ["old"]


@pytestmark_bash
def test_failed_version_is_replaced_by_the_old_one(tmp_path, home):
    result = switch(tmp_path, pack(tmp_path, "new", "exit 1\n"))
    assert result.returncode == 1 and "되돌렸습니다" in result.stdout
    assert (home / "app" / "VERSION").read_text().strip() == "old"
    assert (home / "installed").read_text().split() == ["old"]  # 이전 버전을 다시 설치하고 확인했다
    assert [p.read_text().strip() for p in home.glob("failed/*/VERSION")] == ["new"]


@pytestmark_bash
def test_says_so_when_even_the_old_version_does_not_come_back(tmp_path, home):
    (home / "app" / "deploy" / "install.sh").write_text("exit 1\n", newline="\n")
    result = switch(tmp_path, pack(tmp_path, "new", "exit 1\n"))
    assert result.returncode == 2 and "직접 확인" in result.stdout
    assert (home / "app" / "VERSION").read_text().strip() == "old"


@pytestmark_bash
def test_damaged_file_does_not_touch_the_running_version(tmp_path, home):
    result = switch(tmp_path, pack(tmp_path, "new", INSTALL), damage=True)
    assert result.returncode != 0
    assert (home / "app" / "VERSION").read_text().strip() == "old" and not (home / "installed").exists()
