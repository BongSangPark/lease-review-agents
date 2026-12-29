import pytest


@pytest.fixture(autouse=True)
def metrics_db(monkeypatch, tmp_path):
    """테스트가 실제 운영 기록을 건드리지 않게 한다."""
    path = tmp_path / "metrics.sqlite"
    monkeypatch.setenv("METRICS_DB", str(path))
    return path
