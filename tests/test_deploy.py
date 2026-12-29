import subprocess

import pytest

from scripts import deploy


@pytest.fixture
def commands(monkeypatch):
    """서버에 접속하지 않고 실행하려던 명령만 모은다."""
    done, answers = [], {"status": "", "rev-parse": "abc1234", "ssh": 0}

    def run(*command, **_):
        done.append(command)
        name = next((k for k in answers if k in command), "")
        found = answers.get(name, "")
        return subprocess.CompletedProcess(command, found if isinstance(found, int) else 0, found if isinstance(found, str) else "")
    monkeypatch.setattr(deploy, "run", run)
    monkeypatch.setattr(deploy.release, "problems", lambda result: [])
    monkeypatch.setattr(deploy, "public_version", lambda: "abc1234")
    return done, answers


def names(done):
    return [c[0] if c[0] != "git" else c[1] for c in done]


def test_deploys_after_every_check(commands):
    done, _ = commands
    assert deploy.main() == 0
    order = names(done)
    assert order.index("status") < order.index("archive") < order.index("scp") < order.index("ssh")
    assert any("pytest" in c for c in done[:order.index("scp")])


def test_low_score_never_reaches_the_server(commands, monkeypatch):
    done, _ = commands
    monkeypatch.setattr(deploy.release, "problems", lambda result: ["정확도가 기준보다 낮습니다"])
    assert deploy.main() == 1 and not {"scp", "ssh"} & set(names(done))


def test_uncommitted_change_never_reaches_the_server(commands):
    done, answers = commands
    answers["status"] = " M agents/graph.py\n"
    assert deploy.main() == 1 and not {"scp", "ssh"} & set(names(done))


def test_failed_tests_never_reach_the_server(commands):
    done, answers = commands
    answers["pytest"] = 1
    assert deploy.main() == 1 and not {"scp", "ssh"} & set(names(done))


def test_rollback_on_the_server_is_a_failure(commands):
    commands[1]["ssh"] = 1
    assert deploy.main() == 1


def test_other_version_at_the_public_address_is_a_failure(commands, monkeypatch):
    monkeypatch.setattr(deploy, "public_version", lambda: "old")
    assert deploy.main() == 1
