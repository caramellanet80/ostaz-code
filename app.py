"""أستاذ كود — تطبيق واحد على Space: بوت تيليجرام + الموقع، على نواة واحدة."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

try:  # Gradio موجود في Hugging Face Spaces، ومش لازم على أي استضافة تانية
    import gradio as gr
except Exception:  # noqa: BLE001
    gr = None
import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import tg
from core.config import Settings, load_settings
from core.images import ImageError, prepare_image_from_data_url
from core.providers import ProviderError
from core.ratelimit import RateLimiter, human_wait
from core.tutor import SessionStore, Tutor

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("app")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
COOKIE_NAME = "tutor_sid"

settings: Settings = load_settings()
store = SessionStore(settings.session_ttl_minutes)
tutor = Tutor(settings, store)
limiter = RateLimiter(settings.rate_limit_requests, settings.rate_limit_window_seconds)
ip_limiter = RateLimiter(settings.rate_limit_requests * 4, settings.rate_limit_window_seconds)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("starting: provider=%s model=%s", settings.provider, settings.active_model)
    try:
        info = await tg.setup_webhook(settings)
        logger.info("telegram webhook: %s", info)
    except Exception:  # noqa: BLE001
        logger.exception("telegram webhook setup failed (continuing)")
    yield


app = FastAPI(title="أستاذ كود", docs_url=None, redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _session_id(request: Request) -> tuple[str, bool]:
    sid = request.cookies.get(COOKIE_NAME, "")
    if sid and len(sid) == 32 and all(c in "0123456789abcdef" for c in sid):
        return sid, False
    return uuid.uuid4().hex, True


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _attach_cookie(response: Response, sid: str) -> None:
    response.set_cookie(
        COOKIE_NAME,
        sid,
        max_age=settings.session_ttl_minutes * 60,
        httponly=True,
        samesite="lax",
    )


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/healthz")
async def healthz() -> dict:
    return {
        "ok": True,
        "provider": settings.provider,
        "model": settings.active_model,
        "configured": settings.is_configured,
        "telegram": bool(settings.telegram_bot_token),
    }


@app.get("/api/session")
async def get_session(request: Request) -> JSONResponse:
    sid, is_new = _session_id(request)
    payload = {
        "configured": settings.is_configured,
        "provider": settings.provider,
        "model": settings.active_model,
        "history": store.snapshot(sid),
        "limits": {
            "max_image_mb": settings.max_image_mb,
            "max_input_chars": settings.max_input_chars,
            "requests": settings.rate_limit_requests,
            "window_minutes": max(1, settings.rate_limit_window_seconds // 60),
        },
    }
    response = JSONResponse(payload)
    if is_new:
        _attach_cookie(response, sid)
    return response


@app.post("/api/reset")
async def reset_session(request: Request) -> JSONResponse:
    sid, is_new = _session_id(request)
    store.reset(sid)
    limiter.reset(sid)
    response = JSONResponse({"ok": True})
    if is_new:
        _attach_cookie(response, sid)
    return response


@app.post("/api/explain")
async def explain(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="الطلب مش مفهوم.")

    sid, is_new = _session_id(request)
    ip = _client_ip(request)

    text = str(body.get("text") or "").strip()
    mode = str(body.get("mode") or "auto")

    if len(text) > settings.max_input_chars:
        raise HTTPException(
            status_code=413,
            detail=f"الكود طويل أوي. ابعت الجزء اللي فيه المشكلة بس (أقصى حد {settings.max_input_chars} حرف).",
        )

    wait = limiter.check(sid)
    if wait <= 0:
        wait = ip_limiter.check(ip)
    if wait > 0:
        raise HTTPException(
            status_code=429,
            detail=f"استنى شوية يا بطل 🙂 بعتّ أسئلة كتير. جرّب تاني بعد {human_wait(wait)}.",
        )

    if not settings.is_configured:
        raise HTTPException(status_code=500, detail=settings.missing_key_message())

    images: list[dict] = []
    raw_image = body.get("image")
    if isinstance(raw_image, str) and raw_image:
        try:
            images.append(prepare_image_from_data_url(raw_image, settings.max_image_mb))
        except ImageError as exc:
            raise HTTPException(status_code=400, detail=exc.user_message) from exc

    if not text and not images:
        raise HTTPException(status_code=400, detail="اكتب الكود أو ابعت صورة الأول، وبعدين دوس «اشرحلي».")

    try:
        result = await tutor.reply(
            key=sid,
            text=text,
            images=images,
            force_solution=(mode == "solution"),
            force_lesson=(mode == "lesson"),
        )
    except ProviderError as exc:
        logger.warning("provider error: %s", exc.detail)
        raise HTTPException(status_code=exc.status_code, detail=exc.user_message) from exc

    response = JSONResponse(
        {"reply": result.answer, "stage": result.stage, "attempts": result.attempts}
    )
    if is_new:
        _attach_cookie(response, sid)
    return response


@app.post("/tg")
async def telegram_webhook(request: Request) -> JSONResponse:
    """تيليجرام بيبعت التحديثات هنا. بنرد 200 على طول وبنشتغل في الخلفية."""
    secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
    if secret and request.headers.get("x-telegram-bot-api-secret-token") != secret:
        raise HTTPException(status_code=403, detail="forbidden")
    try:
        update = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse({"ok": True})
    # بنرد 200 على طول وبنشتغل في الخلفية، عشان تيليجرام ميعملش retry لو الموديل اتأخر
    asyncio.create_task(_process_update(update))
    return JSONResponse({"ok": True})


async def _process_update(update: dict) -> None:
    try:
        await tg.handle_update(settings, tutor, store, update)
    except Exception:  # noqa: BLE001
        logger.exception("telegram update failed")


# Gradio بيحتاج تطبيق Gradio جوّه الـSpace؛ بنحط شاشة بسيطة على /ui
if gr is not None:
    with gr.Blocks(title="أستاذ كود") as demo:
        gr.Markdown(
            "## أستاذ كود\n"
            "المدرّس شغال على الصفحة الرئيسية.\n\n"
            "[افتح صفحة الشرح](/)\n\n"
            "أو كلّم البوت على تيليجرام: [@ostaz_code_bot](https://t.me/ostaz_code_bot)"
        )

    app = gr.mount_gradio_app(app, demo, path="/ui")


if __name__ == "__main__":
    port = int(os.getenv("PORT", os.getenv("GRADIO_SERVER_PORT", "7860")))
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")
