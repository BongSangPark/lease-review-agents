# 전월세 계약서 검토 멀티에이전트 PoC

계약서 조항을 법령과 대조해 `위법 / 주의 / 적정`으로 판정합니다. OpenAI가 판정을 쓰고, Claude가 근거와 대조해 채점합니다. 채점을 통과하지 못한 조항은 다시 쓰거나 조문을 다시 검색하고, 세 번 안에 통과하지 못하면 `판단 보류`로 남깁니다.

> 학습용 PoC입니다. 법률 자문이 아니며, 정답셋도 법률가의 검수를 받지 않았습니다.

**데모**: https://52.79.220.3/lease/ (샘플은 누구나 볼 수 있고, 직접 입력한 계약서는 접속 코드가 필요합니다)

**산출물**: [제출 문서(PDF)](demo/전월세계약서검토-산출물-2026-12-26.pdf) · [시연 영상(2분 55초)](demo/lease-review-demo-2026-12-26.mp4) · [실행 로그](demo/logs)

![OpenAI가 미통과 조항을 다시 쓰는 화면](demo/shots/02-평가-미통과-재작성.png)

## 전체 흐름

파란 테두리는 OpenAI, 주황 테두리는 Claude가 맡은 단계입니다.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 34, "rankSpacing": 30, "wrappingWidth": 420, "subGraphTitleMargin": {"top": 4, "bottom": 22}}}}%%
flowchart TD
    U([사용자가 계약서를 넣음])
    U -->|파일 올리기| CODE1{{접속 코드 확인<br>틀리면 거부}}
    U -->|직접 입력| TXT
    U -->|샘플 선택| REC[저장된 실행 결과 재생<br>모델 호출 없음]

    subgraph FILE[파일 읽기]
        PDF[서버에서 글자 추출<br>PDFium]
        OCR[OpenAI가 글자 옮겨 적기<br>gpt-6.1-terra]
        PDF --> TIDY[인적사항·서명란 제거<br>주민번호·계좌번호 등 가림]
        OCR --> TIDY
    end

    CODE1 -->|글자가 든 PDF| PDF
    CODE1 -->|사진·스캔 PDF| OCR
    TIDY --> TXT[입력란에서 사용자가 확인하고 수정]
    TXT -->|검토 시작| CODE2{{접속 코드 확인<br>틀리면 거부}}
    CODE2 --> SPLIT

    subgraph GRAPH[LangGraph 검토 그래프]
        SPLIT[<b>split</b><br>조항 분리·개인정보 가림] --> RET[<b>retrieve</b><br>BM25 + 임베딩 → RRF 상위 4개<br>강행규정 2개는 항상 첨부]
        LAW[(법령 조문 64개)] -.-> RET
        SPLIT -->|24시간 안에 통과한 같은 문장| REP
        RET --> REV[<b>review</b><br>OpenAI가 판정 작성<br>gpt-6.1-terra]
        REV --> EVAL[<b>evaluate</b><br>코드로 인용 확인 후 Claude가 채점<br>claude-opus-5-6]
        EVAL -->|판정·설명 오류| REV
        EVAL -->|근거 부족| RET
        EVAL -->|3회 실패·모델 오류| HOLD[<b>hold</b><br>남은 조항만 판단 보류]
        REV -->|모델 오류| HOLD
        EVAL -->|모두 통과| REP[<b>report</b><br>결과 정리]
        HOLD --> REP
    end

    REP --> OUT([조항별 결과: 위법 · 주의 · 적정 · 판단 보류<br>이유, 조문 원문, 바꿔 쓸 문구])
    REC --> OUT

    classDef openai stroke:#257de0,stroke-width:3px
    classDef claude stroke:#f47230,stroke-width:3px
    class OCR,REV openai
    class EVAL claude
```

| 배운 주제 | 코드 |
|---|---|
| LangGraph 노드·분기·반복 | `agents/graph.py` |
| LangChain 체인, 구조화 출력, 두 모델의 프롬프트 | `agents/models.py` |
| RAG 검색 (BM25 + 임베딩 + RRF) | `agents/retrieval.py` |
| 평가 지표 | `agents/scoring.py`, `scripts/run_eval.py` |
| 운영 모니터링, 비용 계산 | `agents/metrics.py`, `agents/pricing.py`, `public/ops.html` |

- 이미 통과한 조항은 재시도에서 다시 보내지 않습니다.
- 없는 조문을 인용했는지는 모델에 묻지 않고 코드로 확인합니다.
- 근거는 주택임대차보호법, 같은 법 시행령, 민법 임대차 절의 조문 64개입니다. 판례는 없습니다.

## 평가 결과

가상 계약서 3부, 24개 조항입니다. 2026-12-26에 검색 사전 추가 전후로 한 번씩 실행했습니다.

| | 사전 추가 전 | 사전 추가 후 (현재) |
|---|---|---|
| 기대 조문 검색 | 15/24 | 21/24 |
| OpenAI 첫 초안 정확도 | 22/24 | 23/24 |
| 평가 루프 후 정확도 (보류는 오답) | 23/24 | 23/24 |
| 틀린 판정을 그대로 내보낸 조항 (초안 → 루프 후) | 2 → 0 | 1 → 0 |
| 보류 | 1 | 1 |

- **루프의 효과**: 현재 버전에서는 정확도가 오르지 않았습니다. 대신 틀린 초안 1개가 확정되지 않고 보류됐습니다. 추가 전 실행에서는 Claude가 빠진 조문을 지적해 재검색한 뒤 1개가 정답으로 바뀌었습니다.
- **검색 사전의 한계**: 일상어를 법령 용어로 바꾸는 사전은 위 조항들을 보고 만들었습니다. 사전을 고정한 뒤 새로 쓴 질의 12개에서는 전후 모두 10/12로 차이가 없었습니다.
- **표본의 한계**: 24개 조항을 한 번씩 실행한 값이라 한두 조항 차이는 우연일 수 있습니다.
- **알려진 약점**: 판정은 맞아도 더 직접적인 조문을 놓칠 때가 있습니다. 묵시적 갱신 후 해지를 막는 조항에 주택임대차보호법 제6조의2 대신 민법 제639조를 인용한 사례가 있습니다.

## 계약서 파일 올리기

PDF 1개(10쪽) 또는 사진 5장까지, 모두 합쳐 5MB까지 올릴 수 있습니다. 접속 코드가 필요합니다. 읽은 글자는 입력란에 채워지며, 사용자가 확인하고 고친 뒤 검토를 시작합니다.

| 파일 | 읽는 방법 | 외부 전송 |
|---|---|---|
| 글자가 든 PDF | 서버에서 PDFium으로 추출 | 없음 |
| 사진, 스캔한 PDF | `gpt-6.1-terra`가 글자를 옮겨 적음 | 원본이 OpenAI로 전송됨 |

첫 조항 앞의 인적사항과 끝의 서명란은 결과에서 뺍니다. 가상 계약서 한 장으로 확인했을 때 비스듬히 찍은 것처럼 만든 사진과 스캔 PDF 모두 띄어쓰기를 뺀 글자가 원문과 같았습니다. 실제 종이 계약서나 손글씨로는 시험하지 않았습니다.

## 관리자 로그인

화면 맨 아래 `관리자 로그인`으로 들어갑니다. 관리자는 한 명이고, 로그인은 14일 동안 유지됩니다.

| | 방문자 | 관리자 |
|---|---|---|
| 처리 과정 그림 | 보이지 않음(진행 상황 글만 표시) | 보임. `숨기기`로 접을 수 있음 |
| 운영 현황 | 보이지 않음 | 보임 |
| 실시간 검토 | 접속 코드 필요 | 접속 코드 없이 가능 |

비밀번호는 scrypt 해시만 서버의 `/etc/lease-review.env`에 둡니다. 한 주소에서 다섯 번 틀리면 10분 동안 로그인할 수 없습니다. 비밀번호를 바꾸려면 서버에서 `sudo /opt/lease-review/venv/bin/python -B /opt/lease-review/app/deploy/set_admin.py`를 실행합니다. 바꾸면 로그인해 둔 모든 기기에서 로그아웃됩니다.

## 판정 다시 쓰기(캐시)

같은 문장의 조항이 다시 오면 모델을 부르지 않고 앞서 통과한 판정을 보여 줍니다. 표준 계약서처럼 자주 나오는 조항은 비용과 시간이 들지 않고, 기억해 둔 조항은 다시 올려도 판정이 달라지지 않습니다. 아래에 적은 기억하지 않는 조항은 매번 새로 검토합니다.

- **기억하는 것**: Claude 채점을 통과한 판정, 이유, 수정 문구, 근거 조문. 조항 원문은 해시로만 두지만, 이유와 수정 문구에는 조항의 표현이나 금액이 들어갈 수 있습니다. 보류나 오류는 기억하지 않습니다.
- **기억하는 곳과 기간**: 서버 메모리에 최대 24시간, 1,000개. 서비스를 다시 시작하면 비워지므로 모델·프롬프트·법령을 바꾼 뒤에 옛 판정이 남지 않습니다.
- **기억하지 않는 조항**: "전항", "제3조에 따라", "위 금액"처럼 다른 조항에 기대는 문장. 계약서마다 뜻이 달라집니다. 이런 조항만 새로 검토할 때는 계약서 전체를 참고 자료로 함께 보냅니다.
- **기억하지 않는 판정**: 그 조항과 법령에 없는 숫자, 다른 조항에만 있는 금액이나 낱말이 섞인 것. 다른 사용자에게 계약 내용이 보이지 않게 하기 위해서입니다. 두 글자 낱말은 걸러 내지 못합니다.
- 평가(`scripts/run_eval.py`)와 실행 로그는 캐시를 쓰지 않습니다.

## 운영 현황

관리자로 로그인하면 화면 오른쪽 위에 `운영 현황`이 나타납니다. 요청 수, 오류율, 건당 비용, 단계별 시간, 모델별 토큰 사용량을 오늘·7일·30일 단위로 볼 수 있습니다. 검토와 파일 읽기가 끝날 때마다 자동으로 기록됩니다. 저장된 샘플 보기는 모델을 부르지 않으므로 기록하지 않습니다.

- **저장하는 것**: 시각, 종류, 결과, 조항 수, 다시 쓴 판정 수, 단계별 시간, 모델별 토큰과 비용, 오류 종류 이름. 90일이 지나면 지웁니다.
- **저장하지 않는 것**: 계약서 본문, 판정 이유, 파일 이름, 접속 주소.
- **저장 위치**: SQLite 파일 하나입니다. 서버에서는 `/var/lib/lease-review/metrics.sqlite`, 로컬에서는 저장소 폴더의 `metrics.sqlite`이고 `METRICS_DB`로 바꿀 수 있습니다.
- **비용**: `agents/pricing.py`의 단가로 계산한 값이라 실제 청구액과 조금 다를 수 있습니다. 금액이 아주 작은 임베딩, 응답을 받지 못하고 끊긴 호출은 빠져 있습니다. 모델을 바꾸면 단가도 추가해야 합니다.

## 앱 설치

화면 오른쪽 위 `앱 설치`를 누르면 휴대폰 홈 화면이나 PC에 앱으로 설치됩니다. 아이폰은 Safari의 공유 버튼에서 `홈 화면에 추가`를 고릅니다. 앱 스토어를 거치지 않으며, 설치해도 같은 서비스에 연결됩니다. 연결이 없을 때는 화면과 한 번 본 샘플 결과만 볼 수 있습니다. 입력하거나 올린 계약서는 기기에 저장하지 않습니다.

## 문의/개선

화면 오른쪽 위 `문의/개선`에서 접속 코드 없이 누구나 의견을 보낼 수 있습니다. 내용은 5~1,000자이고 연락처는 선택입니다. 보낸 내용은 바로 운영자의 텔레그램과 메일로 전송되며 서버에는 저장하지 않습니다. 두 곳 모두 실패하면 화면에 알리고 적은 내용은 그대로 둡니다. 한 주소에서 10분에 5번, 전체 하루 50번까지 받습니다.

텔레그램 봇 토큰과 대화방 번호는 `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`에 넣습니다. 메일은 운영자의 네이버 주소로만 보내며, 방문자가 적은 메일 주소는 답장 주소로만 넣습니다. 서버에서 `sudo /opt/lease-review/venv/bin/python -B /opt/lease-review/app/deploy/set_mail.py`를 실행해 주소와 애플리케이션 비밀번호를 등록합니다. 둘 다 설정하지 않으면 문의를 받지 않습니다.

## 로컬 실행

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt   # macOS/Linux: .venv/bin/python
cp .env.example .env    # OPENAI_API_KEY, ANTHROPIC_API_KEY, DEMO_CODE 입력
.venv/Scripts/python -m uvicorn api.index:app --port 8010
```

http://127.0.0.1:8010 을 엽니다. 샘플 3개는 저장된 실제 실행 결과를 재생하므로 키가 없어도 볼 수 있습니다. 직접 입력한 계약서는 `DEMO_CODE`에 넣은 접속 코드가 있어야 검토합니다.

```bash
.venv/Scripts/python -m pytest                      # 키 불필요
.venv/Scripts/python scripts/check_retrieval.py     # 검색만 측정 (임베딩 요금)
.venv/Scripts/python scripts/run_eval.py            # 전체 평가, 약 1분 (모델 요금)
.venv/Scripts/python scripts/build_index.py         # 조문을 바꾼 뒤 색인 다시 만들기
```

## 배포 (AWS EC2)

기존 Ubuntu 24.04 서버에 별도 서비스로 추가하고 nginx의 `/lease/` 경로로 엽니다. 키는 서버의 `/etc/lease-review.env`(root만 읽기)에 둡니다.

```bash
# 소스를 /opt/lease-review/app 에 올린 뒤
sudo bash /opt/lease-review/app/deploy/install.sh
```

상태 확인: `systemctl status lease-review`, `journalctl -u lease-review -n 20`

되돌리기:

```bash
sudo systemctl disable --now lease-review
sudo sed -i '/snippets\/lease-review.conf/d' /etc/nginx/sites-available/default
sudo nginx -t && sudo systemctl reload nginx
```

메모리가 작은 서버를 다른 서비스와 함께 쓰므로, 메모리가 부족하면 이 서비스가 먼저 종료되도록 `deploy/lease-review.service`에 한도를 두었습니다. `vercel.json`은 GitHub 푸시로 Vercel에 자동 배포되는 것을 막는 설정입니다.

## 실행 로그

| 파일 | 내용 |
|---|---|
| [`01-tests.log`](demo/logs/01-tests.log) | 자동 테스트 91개 결과 |
| [`02-sample-review.log`](demo/logs/02-sample-review.log) | 샘플 계약서 3부의 노드별 실행 기록 (평가 때 저장한 실제 기록) |
| [`03-upload-live.log`](demo/logs/03-upload-live.log) | 스캔 PDF 읽기부터 결과까지 실시간 실행 |
| [`04-ec2.log`](demo/logs/04-ec2.log) | EC2 서비스 상태와 공개 주소 응답 |

로그에 나온 계약서는 모두 가상입니다. 02는 `python scripts/write_run_log.py samples`, 03은 `python scripts/write_run_log.py upload`로 다시 만들 수 있습니다. 서비스 자체는 사용자가 넣은 계약서 내용을 로그로 남기지 않습니다.

## 개인정보

`문의/개선`에 적은 내용과 연락처는 가리지 않고 텔레그램과 네이버 메일로 전송됩니다.

계약서 본문은 저장하거나 로그로 남기지 않습니다. 통과한 판정 결과만 서버 메모리에 최대 24시간 둡니다. 운영 현황에는 숫자와 결과 상태만 남습니다. 주민번호·전화번호·계좌번호·이메일은 가린 뒤 OpenAI와 Anthropic API로 보냅니다. 이름과 주소는 가리지 않으므로 직접 지워야 합니다. 올린 파일은 메모리에서만 읽고 저장하지 않습니다. 사진과 스캔한 PDF는 가리지 않은 원본이 OpenAI로 전송되므로, 개인정보를 가리고 올리도록 화면에서 안내합니다. 기본 평가 모델 `claude-opus-5-6`은 30일 데이터 보관이 필요한 모델입니다.

## 출처

글꼴: 나눔스퀘어라운드(네이버, SIL OFL 1.1, [`public/font-OFL.txt`](public/font-OFL.txt)). 안내원 그림: OpenAI `gpt-image-2.6-flare`로 만든 가상 인물.

법령 원문: [국가법령정보센터](https://www.law.go.kr). 시행일은 `data/laws/` 각 파일의 첫 줄에 있습니다.
