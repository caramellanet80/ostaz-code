"""الاتصال بمزود الموديل (Gemini أو OpenAI) - نفس الواجهة للاتنين."""

from __future__ import annotations

import logging
import os
from typing import Sequence

import httpx

from .config import Settings
from .prompts import SYSTEM_PROMPT, stage_instruction

logger = logging.getLogger(__name__)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
OPENAI_CHAT_PATH = "/chat/completions"

# رسائل الأخطاء اللي المستخدم بيشوفها - كلها عربي بسيط
MSG_TIMEOUT = "الموديل خد وقت طويل ومردش. جرّب تاني كمان شوية."
MSG_AUTH = "مفتاح الـAPI مش صح أو مش متفعّل. راجع المفتاح في ملف .env."
MSG_QUOTA = "ضغط على المفتاح أكتر من المسموح دلوقتي. استنى دقيقة وجرّب تاني."
MSG_BLOCKED = "مش قادر أرد على الطلب ده. جرّب تصيغ السؤال بطريقة تانية."
MSG_GENERIC = "حصلت مشكلة وأنا بجهز الشرح. جرّب تاني بعد لحظات."


class ProviderError(Exception):
    """خطأ في الموديل، ومعاه رسالة عربي جاهزة للمستخدم."""

    def __init__(
        self,
        user_message: str,
        *,
        detail: str = "",
        status_code: int = 502,
        upstream_status: int | None = None,
    ):
        super().__init__(detail or user_message)
        self.user_message = user_message
        self.detail = detail
        self.status_code = status_code
        self.upstream_status = upstream_status


def _clean(text: str) -> str:
    return (text or "").strip()


async def generate_reply(
    settings: Settings,
    messages: Sequence[dict],
    images: Sequence[dict],
    stage: str,
) -> str:
    """messages: [{"role": "user"|"assistant", "text": ...}]
    images: [{"mime": "image/png", "data": "<base64>"}] - بتتربط بآخر رسالة من الطالب.
    """
    system = SYSTEM_PROMPT + "\n\n" + stage_instruction(stage)
    if not settings.is_configured:
        raise ProviderError(settings.missing_key_message(), status_code=500)

    if settings.provider == "gemini":
        return await _call_gemini(settings, system, messages, images)
    return await _call_openai(settings, system, messages, images)


async def _call_gemini(
    settings: Settings,
    system: str,
    messages: Sequence[dict],
    images: Sequence[dict],
) -> str:
    contents: list[dict] = []
    for index, message in enumerate(messages):
        role = "model" if message.get("role") == "assistant" else "user"
        parts: list[dict] = []
        text = _clean(message.get("text", ""))
        if text:
            parts.append({"text": text})
        if index == len(messages) - 1:
            for image in images:
                parts.append(
                    {
                        "inline_data": {
                            "mime_type": image["mime"],
                            "data": image["data"],
                        }
                    }
                )
        if parts:
            contents.append({"role": role, "parts": parts})

    generation_config: dict = {
        "temperature": settings.temperature,
        "maxOutputTokens": settings.max_output_tokens,
    }
    # موديلات Gemini 3 وأحدث بتفكر لوحدها، وبنخفّض مستوى التفكير عشان الرد ييجي بسرعة
    if settings.thinking_level:
        generation_config["thinkingConfig"] = {"thinkingLevel": settings.thinking_level}

    payload = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": contents,
        "generationConfig": generation_config,
    }

    models = [settings.gemini_model]
    fallback = (os.getenv("GEMINI_FALLBACK_MODEL") or "gemini-3.5-flash-lite").strip()
    if fallback and fallback != settings.gemini_model:
        models.append(fallback)

    headers = {
        "x-goog-api-key": settings.gemini_api_key,
        "Content-Type": "application/json",
    }

    data: dict | None = None
    last_exc: ProviderError | None = None
    for model in models:
        url = GEMINI_URL.format(model=model)
        try:
            data = await _post(url, headers, payload, settings)
            last_exc = None
            break
        except ProviderError as exc:
            # لو الموديل مش بيدعم إعداد التفكير، بنشيله ونجرب تاني مرة واحدة
            if exc.upstream_status == 400 and "thinkingConfig" in payload["generationConfig"]:
                logger.warning("retrying without thinkingConfig: %s", exc.detail)
                payload["generationConfig"].pop("thinkingConfig", None)
                try:
                    data = await _post(url, headers, payload, settings)
                    last_exc = None
                    break
                except ProviderError as exc2:
                    exc = exc2
            # زحمة/كوتا/تايم أوت أو الموديل مش موجود؟ جرّب الموديل البديل
            if (
                exc.upstream_status in {404, 429, 500, 502, 503, 504}
                or exc.status_code in {429, 504}
            ) and model != models[-1]:
                logger.warning(
                    "model %s failed (%s) — trying fallback", model, str(exc.detail)[:200]
                )
                last_exc = exc
                continue
            raise
    if data is None:
        raise last_exc or ProviderError(MSG_GENERIC, status_code=502)

    feedback = data.get("promptFeedback") or {}
    if feedback.get("blockReason"):
        raise ProviderError(MSG_BLOCKED, detail=f"promptFeedback={feedback}", status_code=400)

    candidates = data.get("candidates") or []
    if not candidates:
        raise ProviderError(MSG_GENERIC, detail=f"no candidates: {data}", status_code=502)

    candidate = candidates[0]
    parts = ((candidate.get("content") or {}).get("parts")) or []
    # بنتجاهل أجزاء التفكير (thought) وبناخد الرد النهائي بس
    text = "".join(
        part.get("text", "")
        for part in parts
        if isinstance(part, dict) and not part.get("thought")
    ).strip()
    if not text:
        reason = candidate.get("finishReason", "unknown")
        if reason in {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"}:
            raise ProviderError(MSG_BLOCKED, detail=f"finishReason={reason}", status_code=400)
        raise ProviderError(MSG_GENERIC, detail=f"empty text, finishReason={reason}", status_code=502)
    return text


async def _call_openai(
    settings: Settings,
    system: str,
    messages: Sequence[dict],
    images: Sequence[dict],
) -> str:
    chat_messages: list[dict] = [{"role": "system", "content": system}]
    for index, message in enumerate(messages):
        role = "assistant" if message.get("role") == "assistant" else "user"
        text = _clean(message.get("text", ""))
        if index == len(messages) - 1 and images:
            content: list[dict] = [{"type": "text", "text": text or "شرح الكود اللي في الصورة."}]
            for image in images:
                content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{image['mime']};base64,{image['data']}"},
                    }
                )
            chat_messages.append({"role": role, "content": content})
        else:
            chat_messages.append({"role": role, "content": text})

    payload = {
        "model": settings.openai_model,
        "messages": chat_messages,
        "temperature": settings.temperature,
        "max_tokens": settings.max_output_tokens,
    }
    url = settings.openai_base_url + OPENAI_CHAT_PATH
    headers = {
        "Authorization": f"Bearer {settings.openai_api_key}",
        "Content-Type": "application/json",
    }

    data = await _post(url, headers, payload, settings)
    choices = data.get("choices") or []
    if not choices:
        raise ProviderError(MSG_GENERIC, detail=f"no choices: {data}", status_code=502)
    text = _clean((choices[0].get("message") or {}).get("content") or "")
    if not text:
        raise ProviderError(MSG_GENERIC, detail=f"empty content: {data}", status_code=502)
    return text


async def _post(url: str, headers: dict, payload: dict, settings: Settings) -> dict:
    try:
        async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
            response = await client.post(url, headers=headers, json=payload)
    except httpx.TimeoutException as exc:
        raise ProviderError(MSG_TIMEOUT, detail=f"timeout: {exc}", status_code=504) from exc
    except httpx.HTTPError as exc:
        raise ProviderError(MSG_GENERIC, detail=f"network: {exc}", status_code=502) from exc

    if response.status_code in {401, 403}:
        raise ProviderError(
            MSG_AUTH,
            detail=f"{response.status_code}: {response.text[:400]}",
            status_code=502,
            upstream_status=response.status_code,
        )
    if response.status_code == 429:
        raise ProviderError(
            MSG_QUOTA,
            detail=f"429: {response.text[:400]}",
            status_code=429,
            upstream_status=429,
        )
    if response.status_code >= 400:
        logger.warning("provider error %s: %s", response.status_code, response.text[:800])
        raise ProviderError(
            MSG_GENERIC,
            detail=f"{response.status_code}: {response.text[:400]}",
            status_code=502,
            upstream_status=response.status_code,
        )

    try:
        return response.json()
    except ValueError as exc:
        raise ProviderError(MSG_GENERIC, detail=f"bad json: {response.text[:400]}", status_code=502) from exc
