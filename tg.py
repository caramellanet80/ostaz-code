"""بوت تيليجرام على webhook — نفس النواة التعليمية بتاعة الموقع."""

from __future__ import annotations

import html
import logging
import os
import re
from typing import Any

import httpx

from core.config import Settings
from core.images import ImageError, prepare_image
from core.providers import ProviderError
from core.ratelimit import human_wait
from core.tutor import SessionStore, Tutor

logger = logging.getLogger("tg")

API = "https://api.telegram.org/bot{token}/{method}"
MAX_CHARS = 4000

START_TEXT = (
    "أهلًا يا بطل 👋\n"
    "أنا أستاذ كود، هساعدك تفهم الكود بتاعك.\n\n"
    "ابعتلي:\n"
    "• الكود اللي كتبته (نص عادي)، أو\n"
    "• صورة/سكرين شوت من المسألة أو من الشاشة\n"
    "• فصل/درس كامل وعايزه مشروح: ابعت صورة من صفحته أو انسخ نصه\n\n"
    "وأنا هقولك الغلط فين وليه، وأشرحلك الفكرة ببساطة، وأمشي معاك خطوة خطوة.\n\n"
    "الأوامر: /help للمساعدة، /new تبدأ من الأول."
)

HELP_TEXT = (
    "إزاي تستخدمني:\n"
    "1) ابعت الكود بتاعك كنص، أو صورة واضحة من الشاشة.\n"
    "2) لو الكود فيه غلط، هقولك الغلط فين وليه، وأسيبك تحاول تاني.\n"
    "3) لو حاولت أو طلبت الحل، هشرحلك الحل كامل خطوة بخطوة.\n"
    "4) عندك فصل/درس كامل وعايزه مشروح؟ ابعت صورة من صفحته أو انسخ نصه، وأنا أشرحه بالتفصيل: الفكرة، الحل خطوة بخطوة، وليه كده.\n\n"
    "الأوامر:\n"
    "/start البداية\n"
    "/help المساعدة دي\n"
    "/new نبدأ محادثة جديدة من غير ذاكرة قديمة\n\n"
    "ملاحظة: أنا مدرّس برمجة بس. مش بدخل على أي منصة تعليمية ومش بحل فصول أو امتحانات تلقائي."
)

ACTION_KEYBOARD = {
    "inline_keyboard": [
        [{"text": "عايز الحل الكامل", "callback_data": "solution"}],
        [{"text": "اشرح الفصل بالتفصيل", "callback_data": "lesson"}],
    ]
}


async def call(settings: Settings, method: str, payload: dict | None = None) -> dict:
    url = API.format(token=settings.telegram_bot_token, method=method)
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(url, json=payload or {})
            return response.json()
    except Exception as exc:  # noqa: BLE001
        logger.warning("telegram %s failed: %s", method, exc)
        return {"ok": False, "description": str(exc)}


def split_message(text: str, limit: int = MAX_CHARS) -> list[str]:
    chunks: list[str] = []
    remaining = (text or "").strip()
    while len(remaining) > limit:
        cut = remaining.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(remaining[:cut].strip())
        remaining = remaining[cut:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks or [""]


def to_html(raw: str) -> str:
    """تحويل بسيط وآمن للي بيبعته الموديل لـHTML تيليجرام."""
    parts = (raw or "").split("```")
    out: list[str] = []
    for index, chunk in enumerate(parts):
        if index % 2 == 1:
            body = re.sub(r"^[a-zA-Z0-9+#-]*\n", "", chunk).rstrip()
            out.append(f"<pre>{html.escape(body)}</pre>")
            continue
        safe = html.escape(chunk)
        safe = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", safe)
        safe = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", safe)
        out.append(safe)
    return "".join(out).strip()


async def send(
    settings: Settings, chat_id: int, text: str, with_keyboard: bool = False
) -> list[dict]:
    results: list[dict] = []
    chunks = split_message(text)
    for index, chunk in enumerate(chunks):
        is_last = index == len(chunks) - 1
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": to_html(chunk),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if is_last and with_keyboard:
            payload["reply_markup"] = ACTION_KEYBOARD
        data = await call(settings, "sendMessage", payload)
        if not data.get("ok"):
            payload.pop("parse_mode", None)
            payload["text"] = chunk
            data = await call(settings, "sendMessage", payload)
        results.append(data)
    return results


async def download_file(settings: Settings, file_id: str) -> bytes:
    info = await call(settings, "getFile", {"file_id": file_id})
    result = info.get("result") or {}
    path = result.get("file_path")
    if not path:
        raise RuntimeError("no file_path")
    url = f"https://api.telegram.org/file/bot{settings.telegram_bot_token}/{path}"
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.get(url)
        response.raise_for_status()
        return response.content


async def run_tutor(
    settings: Settings,
    tutor: Tutor,
    chat_id: int,
    user_id: int,
    text: str,
    images: list[dict],
    force_solution: bool = False,
    force_lesson: bool = False,
) -> dict:
    await call(settings, "sendChatAction", {"chat_id": chat_id, "action": "typing"})
    key = f"tg:{user_id}"
    try:
        result = await tutor.reply(
            key=key,
            text=text,
            images=images,
            force_solution=force_solution,
            force_lesson=force_lesson,
        )
    except ProviderError as exc:
        logger.warning("provider error for %s: %s", key, exc.detail)
        await send(settings, chat_id, exc.user_message)
        return {"ok": False, "stage": "error"}
    except Exception:  # noqa: BLE001
        logger.exception("unexpected error")
        await send(settings, chat_id, "حصلت مشكلة غير متوقعة. جرّب تاني بعد لحظات.")
        return {"ok": False, "stage": "error"}

    with_keyboard = result.stage in {"hint", "no_code"}
    await send(settings, chat_id, result.answer, with_keyboard=with_keyboard)
    return {"ok": True, "stage": result.stage, "attempts": result.attempts}


async def handle_update(
    settings: Settings, tutor: Tutor, store: SessionStore, update: dict
) -> None:
    if not settings.telegram_bot_token:
        return

    callback = update.get("callback_query")
    if callback:
        message = callback.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        user_id = (callback.get("from") or {}).get("id") or chat_id
        await call(settings, "answerCallbackQuery", {"callback_query_id": callback.get("id")})
        if not chat_id:
            return
        if callback.get("data") == "solution":
            await run_tutor(
                settings, tutor, chat_id, user_id, "عايز الحل الكامل خطوة خطوة.", [], True, False
            )
        elif callback.get("data") == "lesson":
            await run_tutor(
                settings,
                tutor,
                chat_id,
                user_id,
                "اشرح الفصل بالتفصيل: الفكرة، الحل خطوة بخطوة، وليه كده.",
                [],
                False,
                True,
            )
        return

    message = update.get("message") or update.get("edited_message")
    if not message:
        return

    chat_id = (message.get("chat") or {}).get("id")
    user_id = (message.get("from") or {}).get("id") or chat_id
    if not chat_id:
        return

    text = (message.get("text") or "").strip()

    if text.startswith("/"):
        command = re.split(r"[\s@]", text)[0]
        if command == "/start":
            await send(settings, chat_id, START_TEXT)
            return
        if command in {"/new", "/reset"}:
            store.reset(f"tg:{user_id}")
            await send(settings, chat_id, "تمام، بدأنا من الأول ✨ ابعت الكود الجديد بتاعك.")
            return
        await send(settings, chat_id, HELP_TEXT)
        return

    photos = message.get("photo") or []
    if photos:
        file_id = photos[-1].get("file_id")
        try:
            raw = await download_file(settings, file_id)
            image = prepare_image(raw, settings.max_image_mb)
        except ImageError as exc:
            await send(settings, chat_id, exc.user_message)
            return
        except Exception:  # noqa: BLE001
            logger.exception("photo download failed")
            await send(settings, chat_id, "مش قادر أنزّل الصورة. ابعتها تاني بعد لحظات.")
            return
        await run_tutor(
            settings, tutor, chat_id, user_id, (message.get("caption") or "").strip(), [image]
        )
        return

    document = message.get("document") or {}
    if str(document.get("mime_type") or "").startswith("image/"):
        try:
            raw = await download_file(settings, document.get("file_id"))
            image = prepare_image(raw, settings.max_image_mb)
        except ImageError as exc:
            await send(settings, chat_id, exc.user_message)
            return
        except Exception:  # noqa: BLE001
            logger.exception("document download failed")
            await send(settings, chat_id, "مش قادر أنزّل الصورة. ابعتها تاني بعد لحظات.")
            return
        await run_tutor(
            settings, tutor, chat_id, user_id, (message.get("caption") or "").strip(), [image]
        )
        return

    if text:
        await run_tutor(settings, tutor, chat_id, user_id, text, [])
        return

    if document:
        await send(settings, chat_id, "ابعت الصورة كصورة عادية (مش ملف)، أو اكتب الكود كنص.")
        return

    await send(
        settings,
        chat_id,
        "أنا بفهم الكود المكتوب والصور بس 🙂 ابعت الكود بتاعك كنص أو صورة من المسألة.",
    )


def public_base_url() -> str:
    explicit = (os.getenv("PUBLIC_URL") or "").strip().rstrip("/")
    if explicit:
        return explicit
    external = (os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
    if external:
        return external
    for var in ("SPACE_HOST", "RENDER_EXTERNAL_HOSTNAME"):
        host = (os.getenv(var) or "").strip()
        if host:
            return f"https://{host}"
    return ""


async def setup_webhook(settings: Settings) -> dict:
    if not settings.telegram_bot_token:
        return {"ok": False, "description": "no token"}
    base = public_base_url()
    if not base:
        return {"ok": False, "description": "no public url yet"}
    secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
    payload: dict[str, Any] = {
        "url": f"{base}/tg",
        "allowed_updates": ["message", "callback_query"],
        "drop_pending_updates": True,
    }
    if secret:
        payload["secret_token"] = secret
    result = await call(settings, "setWebhook", payload)
    await call(
        settings,
        "setMyCommands",
        {
            "commands": [
                {"command": "start", "description": "البداية"},
                {"command": "help", "description": "المساعدة"},
                {"command": "new", "description": "جلسة جديدة"},
            ]
        },
    )
    logger.info("webhook -> %s/tg (%s)", base, result.get("ok"))
    return result
