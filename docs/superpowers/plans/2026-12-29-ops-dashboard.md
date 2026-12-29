# 운영 대시보드 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 검토와 파일 읽기마다 비용, 단계별 시간, 오류 여부를 SQLite에 남기고 `/ops` 화면에서 보여 준다.

**Architecture:** `agents/metrics.py`가 실행 하나를 `Run`으로 모아 끝날 때 한 번 저장한다. API는 그래프 이벤트 스트림을 `watch()`로 감싸고, 파일 읽기는 `track()`으로 감싼다. 화면은 `GET /api/ops`의 집계만 받는다.

**Tech Stack:** Python 3.12, 표준 `sqlite3`, FastAPI, 라이브러리 없는 HTML/JS

**Spec:** `docs/superpowers/specs/2026-12-29-operations-design.md`

## Global Constraints

- 계약서 본문, 판정 이유, 파일 이름, 접속 주소는 저장하지 않는다. 오류는 종류 이름만 남긴다.
- 기록에 실패해도 검토는 계속된다.
- 단가를 모르는 모델은 "단가 없음"으로 표시한다.
- 90일이 지난 기록은 지운다. 날짜는 서울 시간으로 나눈다.
- 새 의존성을 추가하지 않는다. 서비스 메모리 한도 320MB를 유지한다.
- 화면 주소는 모두 상대 경로(`/lease/` 아래에서 열린다). 숫자는 `DEMO_CODE`가 있어야 볼 수 있다.

## Review Focus

- 검토 도중 창을 닫음 → "중단"으로 남고 그때까지 든 비용이 보인다 (Task 2)
- 모델이 거부하거나 형식 오류로 끝남 → 이미 쓴 토큰의 비용이 빠지지 않는다 (Task 1)
- DB 파일을 쓸 수 없음 → 검토 결과는 정상으로 나온다 (Task 2)
- 기록이 하나도 없는 첫 화면 → 오류나 NaN 없이 안내가 나온다 (Task 2, 4)
- 사진에서 조항을 못 찾음 → OCR 비용은 남고 오류율에는 넣지 않는다 (Task 3)

---

### Task 1: 단가와 토큰 기록

**Files:** Create `agents/pricing.py`, `tests/test_pricing.py`. Modify `agents/models.py`(`_run`, `ModelError`), `agents/graph.py`(`review`, `evaluate`의 예외 처리), `tests/test_graph.py`

**Interfaces:**
- Produces: `pricing.cost(call: dict) -> float | None`. `call`은 `{"model", "input", "cached", "output", "seconds"}`이고 `input`은 캐시에서 읽은 토큰을 포함한다. `ModelError(message, usage: list[dict])`의 `.usage`.

- [ ] 실패하는 테스트: `gpt-6.1-terra` 입력 21,911/출력 3,657 → 0.040196. `claude-opus-5-6` 입력 41,501/출력 5,877 → 0.283544. `gpt-6.1-terra` 입력 1,000,000 중 캐시 1,000,000 → 0.05. `cached`가 없는 옛 기록도 계산된다. 모르는 모델 → `None`.
- [ ] 실패하는 테스트: 작성 모델이 `ModelError("x", [{"model": "o"}])`를 내면 `state["usage"] == [{"model": "o"}]`이고 모든 조항이 보류된다. 채점 모델도 같다.
- [ ] 구현. 단가표는 100만 토큰당 (입력, 캐시 읽기, 출력): `gpt-6.1-terra` (1.00, 0.05, 5.00), `claude-opus-5-6` (4.00, 0.20, 20.00). `cached`는 LangChain `usage_metadata["input_token_details"]["cache_read"]`.
- [ ] 전체 테스트 통과 후 커밋

### Task 2: 기록 저장과 집계

**Files:** Create `agents/metrics.py`, `tests/test_metrics.py`, `tests/conftest.py`(모든 테스트의 `METRICS_DB`를 `tmp_path`로). Modify `.gitignore`(`metrics.sqlite*`)

**Interfaces:**
- Consumes: `pricing.cost`
- Produces:
  - `track(kind: str)`: 컨텍스트 매니저. `Run`(`steps: list[tuple[str, float]]`, `calls: list[dict]`, `clauses: int`, `held: int`, `error: str`)을 주고, 블록이 끝나면 저장한다. 결과는 `정상`, `일부 보류`(held > 0), `오류`(예외 또는 `error`가 있음), `입력 오류`(`ContractError`), `중단`(`GeneratorExit`).
  - `watch(events) -> Iterator[dict]`: 그래프 이벤트를 그대로 내보내며 종류 `검토`로 기록한다. 이벤트를 받는 쪽이 쓴 시간은 단계 시간에 넣지 않는다.
  - `summary(days: int) -> dict`: `runs, errors, cost, unpriced, reviews, cost_per_review, median_seconds, daily[{date, cost, runs}], steps[{name, seconds}], models[{model, calls, input, cached, output, seconds, cost}], recent[{at, kind, outcome, error, clauses, held, seconds, cost}]`
- 저장 위치: `METRICS_DB` → `$STATE_DIRECTORY/metrics.sqlite` → 저장소의 `metrics.sqlite`

- [ ] 실패하는 테스트: 정상 검토, 일부 보류, 모델 오류, 중간에 `close()`, 예외(종류 이름만 남고 메시지는 DB 파일 어디에도 없음), 계약서 문구가 DB 파일에 없음, 쓸 수 없는 경로에서도 이벤트가 모두 나옴, 빈 DB의 `summary(7)`은 0과 `None`이고 `daily`는 7칸, 90일 지난 기록 삭제, 모르는 모델은 `unpriced`에 셈, 단계 시간은 검토 1건당 평균(재시도는 합침)
- [ ] 구현 후 전체 테스트 통과, 커밋

### Task 3: API 연결

**Files:** Modify `api/index.py`, `agents/documents.py`, `tests/test_documents.py`, `tests/test_api.py`, `scripts/write_run_log.py`(바뀐 인자가 필요할 때만)

**Interfaces:**
- Consumes: `metrics.watch/track/summary`
- Produces: `documents.read_contract(files, usage: list | None = None)`, `documents.transcribe(files, usage: list)`(호출마다 `usage`에 더한다). `GET /api/ops?days=1..90`(헤더 `x-demo-code`), `GET /ops`

- [ ] 실패하는 테스트: 검토 한 번 뒤 `/api/ops`의 `runs == 1`. 코드가 없으면 403, `days=0`과 `days=91`은 422. OCR 뒤 종류 `파일 읽기`와 비용이 남음. 조항을 못 찾은 사진은 `입력 오류`로 남고 `errors == 0`. `/ops`는 200이고 `no-cache`.
- [ ] 구현 후 전체 테스트 통과, 커밋

### Task 4: 화면

**Files:** Create `public/ops.html`. Modify `public/index.html`(머리글에 `운영 현황` 링크)

- [ ] 접속 코드 입력 → 기간(오늘, 7일, 30일) → 요약 숫자 4개, 날짜별 비용 막대, 단계별 평균 시간 막대, 모델별 표, 최근 요청 20건 표. 기존 화면의 색 변수를 쓰고 어두운 화면도 지원한다. 막대에는 마우스·키보드 설명이 붙고 같은 값을 표로도 볼 수 있다.
- [ ] 기록이 없을 때, 코드가 틀릴 때, 단가 없는 모델이 있을 때의 안내를 넣는다.
- [ ] ego-lite로 PC와 390px 너비에서 확인하고 커밋

### Task 5: 배포와 확인

**Files:** Modify `deploy/lease-review.service`(`StateDirectory=lease-review`, `StateDirectoryMode=0700`), `README.md`

- [ ] 실제 모델로 로컬에서 검토 1건을 실행해 저장된 비용을 토큰 수로 다시 계산한 값과 비교한다.
- [ ] `main`에 합치고 GitHub에 올린다. 서버의 현재 `app` 폴더를 백업한 뒤 새 소스를 올리고 `install.sh`를 실행한다.
- [ ] 공개 주소에서 검토 1건과 OCR 1건을 실행해 대시보드에 나오는지, 다른 서비스(`/poppy/` 등)가 그대로인지 확인한다. 과정을 녹화한다.
