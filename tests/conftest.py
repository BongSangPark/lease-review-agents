import pytest


@pytest.fixture(autouse=True)
def metrics_db(monkeypatch, tmp_path):
    """테스트가 실제 운영 기록과 회원 정보를 건드리지 않게 한다."""
    path = tmp_path / "metrics.sqlite"
    monkeypatch.setenv("METRICS_DB", str(path))
    monkeypatch.setenv("MEMBERS_DB", str(tmp_path / "members.sqlite"))
    return path
