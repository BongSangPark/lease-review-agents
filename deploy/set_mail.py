"""문의를 받고 비밀번호 확인번호를 보낼 메일을 등록한다. 서버에서 직접 실행하고 비밀번호를 입력한다(화면에 보이지 않음).

sudo /opt/lease-review/venv/bin/python -B /opt/lease-review/app/deploy/set_mail.py
"""

import getpass
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agents import feedback  # noqa: E402

ENV = Path("/etc/lease-review.env")


def main() -> None:
    if os.geteuid():
        sys.exit("sudo로 실행해 주세요.")
    print("이 주소로 문의를 받고, 회원에게 비밀번호 확인번호를 보냅니다. 보낸 사람으로 이 주소가 회원에게 보입니다.")
    address = input("메일을 보내고 받을 네이버 메일 주소: ").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+@naver\.com", address):
        sys.exit("아이디@naver.com 형식으로 입력해 주세요. 저장하지 않았습니다.")
    password = "".join(getpass.getpass("애플리케이션 비밀번호 (입력해도 보이지 않습니다): ").split())
    if not re.fullmatch(r"[A-Za-z0-9]+", password):
        sys.exit("애플리케이션 비밀번호는 영문과 숫자로만 되어 있습니다. 저장하지 않았습니다.")
    os.environ.update(MAIL_ADDRESS=address, MAIL_PASSWORD=password)
    print("시험 메일을 보내는 중입니다.")
    try:
        feedback.mail("[시험] 문의/개선 메일이 연결되었습니다.", "", "")
    except feedback.smtplib.SMTPAuthenticationError:
        sys.exit("네이버가 로그인을 거절했습니다. IMAP/SMTP가 '사용함'인지, 애플리케이션 비밀번호가 맞는지 확인해 주세요. 저장하지 않았습니다.")
    except Exception as error:  # noqa: BLE001
        sys.exit(f"메일을 보내지 못했습니다({type(error).__name__}). 저장하지 않았습니다.")
    kept = [line for line in ENV.read_text().splitlines() if not line.startswith(("MAIL_ADDRESS=", "MAIL_PASSWORD="))]
    new = ENV.with_name(ENV.name + ".new")
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        file.write("\n".join([*kept, f"MAIL_ADDRESS={address}", f"MAIL_PASSWORD={password}"]) + "\n")
    os.replace(new, ENV)
    subprocess.run(["systemctl", "restart", "lease-review"], check=True)
    print("완료했습니다. 네이버 메일함에서 시험 메일을 확인해 주세요.")


if __name__ == "__main__":
    main()
