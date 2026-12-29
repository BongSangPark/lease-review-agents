#!/bin/bash
# /opt/lease-review/app 에 소스를 올린 뒤 root로 실행한다. 여러 번 실행해도 된다.
# /etc/lease-review.env 에 OPENAI_API_KEY, ANTHROPIC_API_KEY, DEMO_CODE 가 있어야 한다.
# 문의/개선을 받으려면 TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID 도 넣는다.
set -euo pipefail
home=/opt/lease-review
site=/etc/nginx/sites-available/default
cd "$home/app"
test -s /etc/lease-review.env
chown root:root /etc/lease-review.env
chmod 600 /etc/lease-review.env

test -x "$home/venv/bin/python" || python3 -m venv "$home/venv"
nice -n 10 "$home/venv/bin/pip" install -q --no-cache-dir --only-binary :all: -r requirements.txt uvicorn
chown -R root:root "$home"
chmod -R u=rwX,go=rX "$home"

install -m 644 deploy/lease-review.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q lease-review.service
systemctl restart lease-review.service
# 접속만 되는지가 아니라, 방금 올린 버전이 모델과 색인을 읽고 답하는지 본다
health=$(curl --retry 20 --retry-delay 1 --retry-all-errors --fail -s http://127.0.0.1:8780/api/health)
case "$health" in
    *"\"version\":\"$(cat VERSION)\""*) ;;
    *) echo "실행 중인 버전이 올린 버전과 다릅니다: $health" >&2; exit 1 ;;
esac

install -m 644 deploy/nginx-location.conf /etc/nginx/snippets/lease-review.conf
saved=""
if ! grep -q 'snippets/lease-review.conf' "$site"; then
    saved="/var/backups/lease-review-install/$(date +%Y%m%d-%H%M%S)"
    install -d -m 700 "$saved"
    cp -a "$site" "$saved/nginx-default"
    python3 - "$site" <<'PY'
import sys
path = sys.argv[1]
text = open(path).read()
last = "    location / { return 404; }\n"
assert text.count(last) == 1, "Unexpected nginx configuration"
open(path, "w").write(text.replace(last, "    include snippets/lease-review.conf;\n" + last))
PY
fi
if ! nginx -t 2>/tmp/lease-nginx-test; then
    cat /tmp/lease-nginx-test >&2
    [ -n "$saved" ] && cp -a "$saved/nginx-default" "$site"
    echo "nginx 설정이 거부되어 되돌렸습니다." >&2
    exit 1
fi
systemctl reload nginx
echo "설치 완료. 이전 nginx 설정: ${saved:-변경 없음}"
