#!/bin/bash
# 새 버전으로 바꾸고, 설치나 상태 확인에 실패하면 이전 버전으로 되돌린다. scripts/deploy.py가 서버에서 root로 실행한다.
# 사용: release.sh <묶음.tgz> [설치 폴더]     결과: 0 성공, 1 실패해서 되돌림, 2 되돌리기도 실패
set -euo pipefail
archive=$1
home=${2:-/opt/lease-review}
stamp=$(date +%Y%m%d-%H%M%S)
old="$home/releases/$stamp"
trap '' HUP PIPE  # 배포하던 PC의 연결이 끊겨도 바꾸거나 되돌리는 일은 끝까지 한다
say() { echo "$@" || true; }

# 운영 중인 폴더는 새 버전을 다 푼 뒤에 옮긴다
rm -rf "$home/app.new"
mkdir -p "$home/releases" "$home/failed" "$home/app.new"
tar xzf "$archive" -C "$home/app.new"
test -f "$home/app.new/api/index.py"
test -f "$home/app.new/deploy/install.sh"

mv "$home/app" "$old"
mv "$home/app.new" "$home/app"
if (cd "$home/app" && bash deploy/install.sh); then
    say "새 버전 $(cat "$home/app/VERSION")을 켰습니다. 이전 버전: $old"
    exit 0
fi

say "새 버전이 정상으로 켜지지 않아 이전 버전으로 되돌립니다."
mv "$home/app" "$home/failed/$stamp"
mv "$old" "$home/app"
if (cd "$home/app" && bash deploy/install.sh); then
    say "이전 버전으로 되돌렸습니다. 실패한 버전: $home/failed/$stamp"
    exit 1
fi
say "이전 버전도 켜지지 않았습니다. 서버를 직접 확인하세요: journalctl -u lease-review -n 50"
exit 2
