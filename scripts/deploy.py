"""검사를 모두 통과한 커밋만 서버에 올린다. 서버에서 새 버전이 켜지지 않으면 이전 버전으로 돌아간다.

.venv/Scripts/python scripts/deploy.py
"""

import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agents import release  # noqa: E402

SERVER = os.getenv("DEPLOY_SERVER") or "ubuntu@52.79.220.3"
KEY = os.getenv("DEPLOY_KEY") or str(Path.home() / ".ssh" / "market_pulse_ec2")
URL = os.getenv("DEPLOY_URL") or "https://52.79.220.3/lease/"
SHIPPED = ("agents", "api", "data", "deploy", "public", "requirements.txt")


def run(*command: str, quiet: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE if quiet else None, encoding="utf-8")


def tests_pass() -> bool:
    """서로 독립인 테스트 파일을 다섯 묶음으로 나눠 동시에 돌린다."""
    files = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "tests").glob("test_*.py"))
    groups = [files[i::5] for i in range(5)]
    with ThreadPoolExecutor(5) as pool:
        results = list(pool.map(lambda g: run(sys.executable, "-m", "pytest", "-q", *g, quiet=True), groups))
    for result in results:
        print(result.stdout if result.returncode else result.stdout.strip().rpartition("\n")[2], flush=True)
    return not any(result.returncode for result in results)


def public_version() -> str:
    with urllib.request.urlopen(URL + "api/health", timeout=20) as response:
        return json.load(response)["version"]


def stop(reason: str) -> int:
    print(f"\n배포하지 않았습니다: {reason}")
    return 1


def main() -> int:
    print("1/4 커밋 확인", flush=True)
    if changed := run("git", "status", "--porcelain", "--", *SHIPPED, quiet=True).stdout.strip():
        return stop(f"커밋하지 않은 변경이 있습니다.\n{changed}")
    version = run("git", "rev-parse", "--short", "HEAD", quiet=True).stdout.strip()

    print("2/4 평가 기준 확인", flush=True)
    if found := release.problems(release.load()):
        return stop("평가 기준을 넘지 못했습니다.\n- " + "\n- ".join(found))

    print("3/4 자동 테스트", flush=True)
    if not tests_pass():
        return stop("테스트가 실패했습니다.")

    print(f"4/4 서버에 올리기: {version}", flush=True)
    with tempfile.TemporaryDirectory() as folder:
        archive = Path(folder) / "lease.tgz"
        if run("git", "archive", "--format=tar.gz", f"--add-virtual-file=VERSION:{version}\n", "-o", str(archive),
               "HEAD", *SHIPPED).returncode:
            return stop("묶음을 만들지 못했습니다.")
        if run("scp", "-q", "-i", KEY, str(archive), str(ROOT / "deploy" / "release.sh"), f"{SERVER}:/tmp/").returncode:
            return stop("서버에 파일을 올리지 못했습니다.")
    code = run("ssh", "-i", KEY, SERVER, "sudo bash /tmp/release.sh /tmp/lease.tgz; code=$?; rm -f /tmp/lease.tgz /tmp/release.sh; exit $code").returncode
    if code == 1:
        print("\n배포 실패: 새 버전에 문제가 있습니다. 위의 서버 메시지를 확인하세요.")
        return 1
    if code:
        print("\n배포 실패: 서버 상태를 직접 확인하세요.")
        return 1

    try:
        running = public_version()
    except Exception as error:  # noqa: BLE001
        running = type(error).__name__
    if running != version:
        print(f"\n서버는 켜졌지만 공개 주소의 버전이 다릅니다: {running}. {URL} 을 직접 확인하세요.")
        return 1
    print(f"\n배포 완료: {URL} 에서 {version} 버전이 실행 중입니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
