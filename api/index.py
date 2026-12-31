"""Vercel Python 함수 진입점(FastAPI). 로컬: uvicorn api.index:app"""

import hmac
import html
import json
import logging
import os
import re
import sqlite3
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import anyio  # noqa: E402
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response  # noqa: E402
from fastapi.concurrency import run_in_threadpool  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from agents import admin, documents, feedback, guard, lawcheck, members, metrics, release  # noqa: E402
from agents.config import CLAUDE_MODEL, DATA, OPENAI_MODEL  # noqa: E402
from agents.contract import MAX_CHARS, MAX_CLAUSES, ContractError, split_clauses  # noqa: E402
from agents.graph import stream_events  # noqa: E402
from agents.service import contract_text, get_graph  # noqa: E402

log = logging.getLogger(__name__)
VERSION = release.version()  # 켜질 때 한 번만 읽는다. 배포 중에는 파일이 먼저 바뀐다


@asynccontextmanager
async def _life(_: FastAPI):
    stop = threading.Event()
    threading.Thread(target=lawcheck.watch, args=(stop,), daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="전월세 계약서 검토", lifespan=_life)
FRESH = {"Cache-Control": "no-cache"}  # 저장해 두더라도 새 버전이 있는지 매번 확인한다
APP_FILES = {"manifest.webmanifest": "application/manifest+json", "sw.js": "text/javascript", "icon.svg": "image/svg+xml",
             "icon-180.png": "image/png", "icon-192.png": "image/png", "icon-512.png": "image/png"}
LOOKS = {"pretendard-regular.woff2": "font/woff2", "pretendard-bold.woff2": "font/woff2", "guide-a.webp": "image/webp", "guide-b.webp": "image/webp"}
KEEP = {"Cache-Control": "max-age=604800"}  # 크고 잘 바뀌지 않는 글꼴과 그림
VISIT, VISIT_SECONDS = "lease_visit", 1800  # 30분 안에 다시 열면 같은 방문으로 본다
MAX_RUNNING = 3  # 비용은 검토가 끝나야 합산되므로, 동시에 몰려 하루 한도를 크게 넘지 않게 한다
_running = threading.BoundedSemaphore(MAX_RUNNING)
_reading = threading.Lock()  # 메모리가 작은 서버라 파일은 한 번에 하나씩 읽는다


class ReviewStream(StreamingResponse):
    """창을 닫아 연결이 끊겨도 바로 검토를 멈추고 기록을 남긴다. 기본 동작은 가비지 컬렉션 때까지 미뤄진다."""

    def __init__(self, events, **options):
        super().__init__(events, **options)
        self.events = events

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    await run_in_threadpool(self.events.close)
                finally:
                    _running.release()


class ReviewRequest(BaseModel):
    text: str = Field(max_length=20000)
    code: str = Field(default="", max_length=200)


class LoginRequest(BaseModel):
    id: str = Field(max_length=100)
    password: str = Field(max_length=200)


class SignupRequest(LoginRequest):
    email: str = Field(default="", max_length=300)
    adult: bool = False  # 만 14세 이상
    agree: bool = False


class PasswordRequest(BaseModel):
    password: str = Field(max_length=200)


class NewPasswordRequest(PasswordRequest):
    new: str = Field(max_length=200)


class ForgotRequest(BaseModel):
    id: str = Field(max_length=100)
    email: str = Field(max_length=300)


class ResetRequest(BaseModel):
    id: str = Field(max_length=100)
    code: str = Field(max_length=20)
    new: str = Field(max_length=200)


class FeedbackRequest(BaseModel):
    text: str
    contact: str = ""


def _is_admin(request: Request) -> bool:
    return admin.valid(request.cookies.get(admin.COOKIE, ""))


def _address(request: Request) -> str:
    return request.headers.get("x-real-ip") or request.client.host


def _check_code(request: Request, given: str) -> None:
    if guard.free() or _is_admin(request):
        return
    expected = os.getenv("DEMO_CODE", "")
    if not expected:
        raise HTTPException(503, "서버에 접속 코드가 설정되지 않아 실시간 검토를 쓸 수 없습니다.")
    if not hmac.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(403, "접속 코드가 맞지 않습니다.")


def _blocked(kind: str, error: guard.Blocked) -> HTTPException:
    metrics.blocked(kind, error.reason)
    return HTTPException(429 if error.reason == "비용 한도" else 422, str(error))


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


@app.exception_handler(members.Refused)
def member_refused(_: Request, error: members.Refused) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, error.status)


@app.exception_handler(sqlite3.Error)
def storage_failed(_: Request, error: sqlite3.Error) -> JSONResponse:
    log.error("storage failed: %s", type(error).__name__)
    return JSONResponse({"detail": "회원 정보를 읽지 못했습니다. 잠시 후 다시 시도해 주세요."}, 503)


def _keep(response: Response, name: str, value: str, seconds: int) -> None:
    path = os.getenv("PUBLIC_PATH")  # 공개 서버에서만 정한다. 같은 주소의 다른 앱에는 쿠키를 보내지 않는다
    response.set_cookie(name, value, max_age=seconds, path=path or "/", secure=bool(path), httponly=True, samesite="strict")


def _forget(response: Response, name: str) -> None:
    response.delete_cookie(name, path=os.getenv("PUBLIC_PATH") or "/")


def _member(request: Request) -> dict | None:
    return members.current(request.cookies.get(members.COOKIE, ""))


def signed_in(request: Request) -> bool:
    return _is_admin(request) or bool(_member(request))


def _need_login(ok: bool = Depends(signed_in)) -> None:
    if not ok:
        raise HTTPException(401, "로그인해 주세요.")


MEMBERS_ONLY = [Depends(_need_login)]  # 화면만 막으면 주소를 직접 불러 우회할 수 있다


def _member_id(request: Request) -> str:
    if member := _member(request):
        return member["id"]
    raise HTTPException(401, "로그인해 주세요.")


@app.get("/api/me")
def me(request: Request) -> dict:
    is_admin = _is_admin(request)
    return {"admin": is_admin, "member": None if is_admin else _member(request)}


@app.post("/api/visit")
def visit(request: Request, response: Response) -> dict:
    """화면을 열 때마다 부른다. 쿠키에는 다녀간 날짜만 있고 사람을 구별하는 값은 없다."""
    try:
        day, today = metrics.visits(request.cookies.get(VISIT, ""))
    except sqlite3.Error as error:
        log.error("visit not counted: %s", type(error).__name__)
        raise HTTPException(503, "방문 수를 읽지 못했습니다.")
    _keep(response, VISIT, day, VISIT_SECONDS)
    return {"today": today}


@app.post("/api/signup")
def signup(given: SignupRequest, request: Request, response: Response) -> dict:
    if not given.adult:
        raise HTTPException(422, "만 14세 이상만 가입할 수 있습니다.")
    if not given.agree:
        raise HTTPException(422, "개인정보 수집에 동의해야 가입할 수 있습니다.")
    _keep(response, members.COOKIE, members.signup(given.id, given.email, given.password, _address(request)), members.SESSION)
    _forget(response, admin.COOKIE)
    return {"ok": True}


@app.post("/api/login")
def login(given: LoginRequest, request: Request, response: Response) -> dict:
    """회원과 관리자가 같은 화면에서 로그인한다."""
    if admin.ready() and given.id.strip() == os.environ["ADMIN_ID"]:
        given.id = given.id.strip()
        result = admin_login(given, request, response)
        _forget(response, members.COOKIE)
        return result
    _keep(response, members.COOKIE, members.login(given.id, given.password, _address(request)), members.SESSION)
    _forget(response, admin.COOKIE)
    return {"admin": False}


@app.post("/api/logout")
def logout(request: Request, response: Response) -> dict:
    members.logout(request.cookies.get(members.COOKIE, ""))
    _forget(response, members.COOKIE)
    _forget(response, admin.COOKIE)
    return {"ok": True}


@app.post("/api/forgot")
def forgot(given: ForgotRequest, request: Request, later: BackgroundTasks) -> dict:
    if message := members.forgot(given.id, given.email, _address(request)):
        later.add_task(members.post, message)
    return {"ok": True}


@app.post("/api/reset")
def reset(given: ResetRequest, response: Response) -> dict:
    _keep(response, members.COOKIE, members.reset(given.id, given.code, given.new), members.SESSION)
    _forget(response, admin.COOKIE)
    return {"ok": True}


@app.post("/api/account/password")
def change_password(given: NewPasswordRequest, request: Request, response: Response) -> dict:
    token = members.change_password(_member_id(request), given.password, given.new, _address(request))
    _keep(response, members.COOKIE, token, members.SESSION)
    return {"ok": True}


@app.post("/api/account/delete")
def leave(given: PasswordRequest, request: Request, response: Response) -> dict:
    members.leave(_member_id(request), given.password, _address(request))
    _forget(response, members.COOKIE)
    return {"ok": True}


@app.post("/api/admin/login")
def admin_login(given: LoginRequest, request: Request, response: Response) -> dict:
    if not admin.ready():
        raise HTTPException(503, "서버에 관리자 계정이 설정되지 않았습니다.")
    try:
        if not admin.check(given.id, given.password, _address(request)):
            raise HTTPException(401, "아이디나 비밀번호가 맞지 않습니다.")
    except admin.TooMany:
        raise HTTPException(429, "여러 번 틀려 잠시 로그인할 수 없습니다. 10분 뒤에 다시 시도해 주세요.")
    _keep(response, admin.COOKIE, admin.issue(), admin.SESSION)
    return {"admin": True}


@app.get("/api/health")
def health() -> dict:
    """배포 직후 확인용. 키, 색인, 모델 설정에 문제가 있으면 503을 돌려준다. 모델은 부르지 않는다."""
    try:
        get_graph()
        ready = release.evaluated_models() == (OPENAI_MODEL, CLAUDE_MODEL)
    except Exception as error:  # noqa: BLE001
        log.error("health failed: %s", type(error).__name__)
        ready = False
    if not ready:
        raise HTTPException(503, "서비스가 준비되지 않았습니다.")
    return {"ok": True, "version": VERSION}


@app.get("/api/samples", dependencies=MEMBERS_ONLY)
def samples() -> dict:
    return {
        "needs_code": not guard.free(),
        "models": {"openai": OPENAI_MODEL, "claude": CLAUDE_MODEL},
        "limits": {"chars": MAX_CHARS, "clauses": MAX_CLAUSES, "bytes": documents.MAX_BYTES, "photos": documents.MAX_PHOTOS},
        "samples": [{"id": s["id"], "title": s["title"], "summary": s["summary"], "text": contract_text(s)}
                    for s in _read(DATA / "samples" / "samples.json")],
        "articles": {a["id"]: a for a in _read(DATA / "index.json")["articles"]},
    }


@app.get("/api/recorded/{sample_id}", dependencies=MEMBERS_ONLY)
def recorded(sample_id: str) -> dict:
    path = DATA / "recorded" / f"{sample_id}.json"
    if not re.fullmatch(r"[a-z]+", sample_id) or not path.is_file():
        raise HTTPException(404, "저장된 결과가 없습니다.")
    return _read(path)


@app.get("/api/eval", dependencies=MEMBERS_ONLY)
def evaluation() -> dict:
    path = DATA / "eval_result.json"
    if not path.is_file():
        raise HTTPException(404, "아직 평가 결과가 없습니다.")
    before = DATA / "eval_result_before_terms.json"
    return {**_read(path), "before": _read(before)["summary"] if before.is_file() else None}


@app.post("/api/review", dependencies=MEMBERS_ONLY)
def review(request: ReviewRequest, http: Request) -> StreamingResponse:
    _check_code(http, request.code)
    try:
        guard.check(request.text, split_clauses(request.text))  # 스트림을 열기 전에 입력 오류를 알려 준다
    except guard.Blocked as error:
        raise _blocked("검토", error)
    except ContractError as error:
        raise HTTPException(422, str(error))
    if not _running.acquire(blocking=False):
        raise HTTPException(429, "지금 검토 중인 사람이 많습니다. 잠시 후 다시 시도해 주세요.")
    try:
        guard.check_budget()
    except BaseException as error:
        _running.release()
        raise _blocked("검토", error) if isinstance(error, guard.Blocked) else error

    def stream():
        try:
            for event in metrics.watch(stream_events(get_graph(), request.text)):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except Exception as error:  # noqa: BLE001 — 계약서 본문이 섞일 수 있어 종류만 남긴다
            log.error("review stream failed: %s", type(error).__name__)
            message = {"node": "error", "message": "검토 중 서버 오류가 났습니다. 잠시 후 다시 시도해 주세요."}
            yield f"data: {json.dumps(message, ensure_ascii=False)}\n\n"

    return ReviewStream(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


def _read_files(files) -> dict:
    decoded, usage = documents.decode(files), []
    with metrics.track("파일 읽기") as run:
        try:
            result = documents.read_contract(decoded, usage)
        finally:
            run.calls += [("extract", call) for call in usage]
        run.clauses = result["clauses"]
    return result


@app.post("/api/extract", dependencies=MEMBERS_ONLY)
async def extract(request: Request) -> dict:
    """PDF나 사진에서 조항을 읽는다. 본문을 받기 전에 접속 코드부터 확인한다."""
    _check_code(request, unquote(request.headers.get("x-demo-code", "")))
    try:
        await run_in_threadpool(guard.check_budget)
    except guard.Blocked as error:
        raise _blocked("파일 읽기", error)
    if not _reading.acquire(blocking=False):
        raise HTTPException(429, "다른 파일을 읽는 중입니다. 잠시 후 다시 시도해 주세요.")
    try:
        body = bytearray()
        with anyio.fail_after(60):  # 아주 느리게 보내며 다른 사람을 막지 못하게 한다
            async for chunk in request.stream():
                body += chunk
                if len(body) > documents.MAX_BYTES * 1.4:  # base64는 원본보다 약 1.33배 크다
                    raise HTTPException(413, f"파일은 모두 합쳐 {documents.MAX_BYTES // 1024 // 1024}MB까지 올릴 수 있습니다.")
        try:
            files = json.loads(body)["files"]
        except (ValueError, KeyError, TypeError):
            raise HTTPException(422, "요청 형식이 맞지 않습니다.")
        del body
        return await run_in_threadpool(_read_files, files)
    except ContractError as error:
        raise HTTPException(422, str(error))
    except TimeoutError:
        raise HTTPException(408, "파일을 받는 데 너무 오래 걸렸습니다. 다시 시도해 주세요.")
    except HTTPException:
        raise
    except Exception as error:  # noqa: BLE001 — 계약서 내용이 섞일 수 있어 종류만 남긴다
        log.error("extract failed: %s", type(error).__name__)
        raise HTTPException(502, "파일을 읽는 중 오류가 났습니다. 잠시 후 다시 시도해 주세요.")
    finally:
        _reading.release()


@app.post("/api/feedback")
def send_feedback(message: FeedbackRequest, request: Request) -> dict:
    """문의/개선. 접속 코드 없이 누구나 보낼 수 있다."""
    text, contact = message.text.strip(), message.contact.strip()
    if not feedback.MIN_CHARS <= len(text) <= feedback.MAX_CHARS or len(contact) > feedback.MAX_CONTACT:
        raise HTTPException(422, f"내용은 {feedback.MIN_CHARS}자 이상 {feedback.MAX_CHARS:,}자 이하로, 연락처는 {feedback.MAX_CONTACT}자 이하로 적어 주세요.")
    if not feedback.ready():
        raise HTTPException(503, "서버에 문의 받는 곳이 설정되지 않았습니다.")
    try:
        feedback.send(text, contact, _address(request))
    except feedback.TooMany:
        raise HTTPException(429, "문의가 많아 잠시 받을 수 없습니다. 나중에 다시 보내 주세요.")
    except Exception as error:  # noqa: BLE001 — 문의 내용과 토큰이 섞일 수 있어 종류만 남긴다
        log.error("feedback failed: %s", type(error).__name__)
        raise HTTPException(502, "문의를 보내지 못했습니다. 잠시 후 다시 시도해 주세요.")
    return {"ok": True}


@app.get("/api/ops")
def operations(request: Request, days: int = Query(7, ge=1, le=metrics.KEEP_DAYS)) -> dict:
    if not _is_admin(request):
        raise HTTPException(401, "관리자로 로그인해 주세요.")
    try:
        return {**metrics.summary(days), "daily_limit": guard.DAILY_LIMIT_USD, "law_check": lawcheck.load(), "members": members.count()}
    except Exception as error:  # noqa: BLE001
        log.error("operations failed: %s", type(error).__name__)
        raise HTTPException(503, "운영 기록을 읽지 못했습니다. 서버의 기록 파일을 확인해 주세요.")


@app.post("/api/ops/laws")
def check_laws(request: Request) -> dict:
    if not _is_admin(request):
        raise HTTPException(401, "관리자로 로그인해 주세요.")
    try:
        return lawcheck.run(lawcheck.articles())
    except lawcheck.Busy:
        raise HTTPException(409, "이미 확인하고 있습니다. 잠시 뒤 새로고침해 주세요.")


@app.get("/ops")
def operations_page() -> FileResponse:
    return FileResponse(ROOT / "public" / "ops.html", headers=FRESH)


@app.get("/login")
@app.get("/signup")
@app.get("/account")
@app.get("/forgot")
def member_page() -> FileResponse:
    return FileResponse(ROOT / "public" / "member.html", headers=FRESH)


@app.get("/privacy")
def privacy_page() -> HTMLResponse:
    """책임자 연락처는 공개 저장소에 남지 않게 서버 설정에서 읽는다."""
    page = (ROOT / "public" / "privacy.html").read_text(encoding="utf-8")
    page = page.replace("{{책임자}}", html.escape(os.getenv("PRIVACY_OFFICER") or "운영자"))
    page = page.replace("{{연락처}}", html.escape(os.getenv("PRIVACY_CONTACT") or "로그인한 뒤 화면의 문의/개선"))
    return HTMLResponse(page, headers=FRESH)


@app.get("/")
def home(ok: bool = Depends(signed_in)) -> Response:
    if not ok:
        return RedirectResponse("login", 303, headers=FRESH)
    return FileResponse(ROOT / "public" / "index.html", headers=FRESH)


@app.get("/{name}")
def app_file(name: str) -> FileResponse:
    """앱 설치에 필요한 파일."""
    if name in LOOKS:
        return FileResponse(ROOT / "public" / name, media_type=LOOKS[name], headers=KEEP)
    if name not in APP_FILES:
        raise HTTPException(404, "없는 주소입니다.")
    return FileResponse(ROOT / "public" / name, media_type=APP_FILES[name], headers=FRESH)
