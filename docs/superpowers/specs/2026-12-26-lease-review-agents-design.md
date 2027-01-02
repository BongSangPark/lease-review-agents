# 전월세 계약서 검토 멀티에이전트 PoC (`lease-review-agents`)

## Context

- **요청**: OpenAI·Claude 두 에이전트, 평가할 거리, RAG, 노드, LangChain, LangGraph를 담은 LLM 서비스 PoC.
- **사용자가 고른 것**: 주제는 전월세 계약서 검토, 협업 방식은 OpenAI 작성 → Claude 평가.
- **목적(내 해석)**: 수업에서 배운 요소를 한 서비스로 엮는 포트폴리오·팀플 전 워밍업.
- **보여줄 것**: "Claude 평가 루프를 붙이면 OpenAI 단독보다 실제로 나아지는가"를 숫자로 확인한다. 나아지지 않으면 그 결과를 그대로 싣는다.

## 사용자가 보는 화면

```
┌ 전월세 계약서 검토 ─────────────── [검토] [평가 결과] ┐
│ 샘플: (전세) (월세) (갱신)    또는 계약서 붙여넣기     │
├──────────────────┬───────────────────────────────────┤
│ 계약서 입력       │ 분리 → 검색 → OpenAI → Claude → 완료│
│ 1. 임차인은 갱신  │        ↑__________↵ 2회차 진행 중   │
│    요구권을 …     ├───────────────────────────────────┤
│                  │ 1조  위법  주택임대차보호법 제6조의3 │
│                  │   이유 · 근거 조문 원문 · 수정 문구  │
│                  │   ▸ OpenAI 초안 ↔ Claude 지적 기록  │
│ [검토 시작]       │ 2조  적정 …   3조  판단 보류 …      │
└──────────────────┴───────────────────────────────────┘
```

- 조항별 판정은 `위법 / 주의 / 적정 / 판단 보류`. "법률 자문이 아님"을 화면에 표시한다.
- 평가 결과 탭에는 아래 "평가" 지표와 실행 날짜·모델명을 표시한다.

## 그래프 (LangGraph)

```
START → split → retrieve → review(OpenAI) → evaluate(Claude) ─┬ 전부 통과 ───→ report → END
                   ↑            ↑                             ├ 근거 부족 ───→ retrieve
                   │            └──── 판정·설명 오류 ──────────┤
                   └──────────────────────────────────────────┤
                                                              └ 3회 소진 ───→ hold → report
```

| 노드 | 하는 일 |
|---|---|
| `split` | 규칙 기반 조항 분리. 주민번호·전화·계좌번호 마스킹. 최대 20개 조항(업로드 추가 때 15개에서 늘림)·6,000자 |
| `retrieve` | 조항별 BM25 + 임베딩 → RRF 상위 4개. 강행규정(주택임대차보호법 제10조, 민법 제652조)은 항상 첨부 |
| `review` | OpenAI가 대기 중인 조항만 한 번에 판정: 판정, 이유, 근거 ID, 수정 문구 |
| `evaluate` | 코드로 근거 ID 실재 여부를 먼저 확인한 뒤, Claude가 근거 일치·판정 타당성·인용 적절성을 채점하고 피드백·재검색어를 반환. 통과 여부는 코드가 계산 |
| `hold` | 3회 안에 통과 못 했거나 평가가 불가능한 조항만 보류. 통과한 조항은 그대로 유지 |
| `report` | 조항별 결과와 시도 기록 정리 |

- 재시도할 조항 중 하나라도 근거 부족이면 `retrieve`로 간다. 이때 근거가 부족한 조항만 다시 검색하고, 이어서 미통과 조항 전체를 다시 작성한다.
- Claude는 채점만 하고 답을 직접 쓰지 않는다.

## 기술 선택

| 항목 | 선택 | 이유 |
|---|---|---|
| 화면·API | HTML 한 장 + FastAPI(SSE), Vercel Python 함수 | 노드 진행을 실시간 표시. Streamlit은 Vercel에서 별도 컨테이너가 필요 |
| 색인 | 미리 만든 임베딩 파일을 repo에 포함 | 조문이 백여 개 수준이라 DB·리랭커 불필요 |
| 작성 모델 | `gpt-6.1-terra` | 기존 `종합선물세트`에서 쓰던 모델 |
| 평가 모델 | `claude-opus-5-6`, effort `medium` | 현재 기본 Opus. 30일 데이터 보관이 필요한 모델 |
| 임베딩 | `text-embedding-3-small` | 기존과 동일 |

LangChain 1.x로 두 모델을 `ChatPromptTemplate | model.with_structured_output(...)` 형태로 통일한다. Claude 쪽 주의점:
- 강제 tool 호출과 `temperature`는 400 오류가 나므로 `thinking={"type":"adaptive"}`, `method="json_schema"`, `max_tokens=16000`을 쓴다. 스키마에 dict 필드는 넣지 않는다.
- 설치한 `langchain-anthropic`이 이 모델 ID를 아는지 먼저 확인한다.
- 거부 대비 `fallbacks: "default"`를 켠다(LangChain에서 전달되는지 확인). 거부·스키마 실패는 1회 재시도 후 해당 조항 보류.

## 근거 자료

- `주택임대차보호법`: `2026-12-22/종합선물세트/data/`의 원문을 재사용하되 현행본인지 확인.
- **추가**: `주택임대차보호법 시행령`(증액 5%·전환율, 2026-07-01 시행본)과 `민법` 제618~654조(수선·연체 해지·부속물·강행규정). 특약의 쟁점 상당수가 이 조문에 있다.
- 국가법령정보센터 원문에서 가져오고 시행일과 출처를 파일 머리에 적는다. 판례는 넣지 않으며, 판례가 필요한 쟁점은 `주의`로 둔다.

## 평가

- **정답셋**: 가상 계약서 3부, 약 24개 조항에 기대 판정과 기대 조문을 붙인다. 갱신요구권 포기·1년 기간 강제·10% 인상·전입신고 금지·1회 연체 해지 같은 위법 조항, 정상 조항, 함정 조항(예: 유익비 포기는 제652조 목록에 없음)을 섞는다.
- 정답은 실행 전에 확정하고, 결과에 맞춰 바꾸지 않는다. 법률가 검수본이 아니라는 점을 화면과 README에 적는다.
- **지표**: 판정 정확도, 위법 조항 재현율, 정상 조항 오경보율, 기대 조문 검색률·인용률, 1차 통과율, 최종 통과율, 보류율, 호출 수·토큰·시간.
- **핵심 비교**: 같은 실행에서 OpenAI 첫 초안과 평가 루프 후 최종 결과를 나란히 비교. 보류는 오답으로 센 값과 제외한 값을 모두 표시.
- `scripts/run_eval.py`가 계약서 3부를 동시에 돌려 `data/eval_result.json`에 저장한다.

## 공개 배포 시 비용·개인정보 보호

- 누구나 볼 수 있는 샘플은 **저장된 실제 실행 기록**을 재생하고 "저장된 결과"라고 표시한다. API 호출 없음.
- 직접 입력한 계약서의 실시간 검토는 접속 코드(`DEMO_CODE`)가 있어야 실행된다.
- 계약서 본문은 서버에 저장하거나 로그로 남기지 않는다. 두 회사 API로 전송된다는 안내를 입력란 옆에 표시한다.

## 파일 구성

위치 `C:\AI심화-15\lease-review\2026-12-26\lease-review-agents`

```
api/index.py          FastAPI: /api/review(SSE), /api/samples, /api/eval
public/index.html     화면
agents/graph.py       State, 노드, 분기
agents/models.py      OpenAI·Claude 체인, 프롬프트, 출력 스키마
agents/retrieval.py   BM25 + 임베딩 + RRF
agents/contract.py    조항 분리, 마스킹
scripts/build_index.py, scripts/run_eval.py
data/laws, data/samples, data/recorded, data/index.json, data/eval_result.json
tests/  docs/superpowers/specs/  README.md  vercel.json
```

재사용할 코드:
- `2026-12-22/종합선물세트/rag/chunking.py`의 `split_document`(조문 단위 청킹), `rag/retrieval.py`의 `rrf_fuse`
- `ai15-student-demos/demos/week-03-monday-rag-eval/rag.py`의 `tokens`(한글 2글자 토큰)와 분기 구조
- `2026-12-22/public-rag-chatbot`의 `vercel.json`, `.gitignore`

## 실행 순서

1. 폴더 생성, `git init`, `orca repo add`, venv, 의존성 버전 고정. 이 설계를 `docs/superpowers/specs/2026-12-26-lease-review-agents-design.md`로 저장.
2. LangChain 경유로 두 모델을 한 번씩 호출해 구조화 출력이 되는지 확인. 여기서 막히면 이후 설계에 영향이 있으므로 가장 먼저 한다.
3. 법령 수집, 색인 생성, 정답셋 확정.
4. 테스트를 먼저 쓰며 `contract` → `retrieval` → `graph`(가짜 모델) → API 순으로 구현.
5. 화면 구현 후 로컬에서 ego-lite로 확인.
6. 실제 모델로 평가 실행, 샘플 실행 기록 저장.
7. GitHub 공개 repo `BongSangPark/lease-review-agents` 생성·푸시. 커밋 이메일은 GitHub noreply 주소를 이 repo에만 설정.
8. Vercel 배포(서울 `icn1`, Python 3.12 이상). 환경변수 `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `DEMO_CODE` 등록.
9. GitHub → Vercel → ego-lite 시연을 녹화해 `demo/`에 mp4로 저장. 키 입력 화면은 녹화하지 않는다. 끝난 뒤 앱 화면은 ego-lite에 열어 둔다.

미리 확인된 환경 문제:
- Vercel CLI가 한글 PC 이름 때문에 `whoami`부터 오류가 난다. PC 이름은 바꾸지 않고 ego-lite의 Vercel 대시보드에서 GitHub repo를 연결한다.
- `ffmpeg`가 없다. ego-browser의 녹화 기능을 먼저 확인하고, 없으면 venv에 `imageio-ffmpeg`를 설치한다.
- API 키는 `C:\AI심화-15\.env`에서 읽고(`AI_KEYS_FILE`), 프로젝트에 복사하거나 커밋하지 않는다.

## 검증

- **단위 테스트(키 불필요)**: 조항 분리·마스킹, 기대 조문 검색, 없는 근거 ID 차단, 통과·재작성·재검색·3회 보류 분기, 통과한 조항이 재시도에서 바뀌지 않는지, 접속 코드 없는 실시간 호출 거부.
- **실제 모델**: `run_eval.py` 완주 후 지표 확인. 모델 호출은 회차당 2회(OpenAI 1, Claude 1)라 계약서 3부에 최소 6회, 최대 18회.
- **로컬 화면(ego-lite)**: 샘플 재생, 직접 입력 검토, 빈 입력·길이 초과·모델 오류 안내.
- **배포 후(ego-lite)**: 공개 URL에서 샘플 재생, 코드로 실시간 검토 1회, 코드 없이 거부되는지 확인.
- **공개 전**: 커밋 내역에 키·이메일이 없는지 검사.

## 구현하면서 바뀐 점

- 조문이 짧아 `split_document`로 나누지 않고 조문 하나를 청크 하나로 썼다.
- 일상어와 법령 용어의 차이로 검색이 약해 용어 사전을 추가했다. 새 질의에서는 효과가 확인되지 않았다(README 참고).
- 제출용 로컬 화면 캡처를 `demo/shots/`에 추가했다.
- 사용자 요청으로 배포 대상을 Vercel에서 AWS EC2로 바꿨다(기존 서버의 `/lease/` 경로).
