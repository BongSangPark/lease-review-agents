"""관리자 아이디와 비밀번호를 정한다. 서버에서 직접 실행한다. 비밀번호는 해시만 저장한다.

sudo /opt/lease-review/venv/bin/python -B /opt/lease-review/app/deploy/set_admin.py
"""

import getpass
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agents import admin  # noqa: E402

ENV = Path("/etc/lease-review.env")


def main() -> None:
    if os.geteuid():
        sys.exit("sudo로 실행해 주세요.")
    if sys.stdin.isatty():
        name = input("관리자 아이디: ").strip()
        password = getpass.getpass("비밀번호 (12자 이상, 입력해도 보이지 않습니다): ")
        if password != getpass.getpass("한 번 더: "):
            sys.exit("두 비밀번호가 다릅니다. 저장하지 않았습니다.")
    else:
        name, password = (sys.stdin.readline().rstrip("\r\n") for _ in range(2))
    if not re.fullmatch(r"[A-Za-z0-9._-]{3,30}", name) or len(password) < 12:
        sys.exit("아이디는 영문·숫자 3~30자, 비밀번호는 12자 이상이어야 합니다. 저장하지 않았습니다.")
    kept = [line for line in ENV.read_text().splitlines() if not line.startswith(("ADMIN_ID=", "ADMIN_PASSWORD_HASH="))]
    new = ENV.with_name(ENV.name + ".new")
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        file.write("\n".join([*kept, f"ADMIN_ID={name}", f"ADMIN_PASSWORD_HASH={admin.hash_password(password)}"]) + "\n")
    os.replace(new, ENV)
    subprocess.run(["systemctl", "restart", "lease-review"], check=True)
    print("완료했습니다. 전에 로그인한 기기에서는 다시 로그인해야 합니다.")


if __name__ == "__main__":
    main()
