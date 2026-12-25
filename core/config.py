"""إعدادات المشروع - كل حاجة بتتقرا من ملف .env"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _str(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return default if value is None else value.strip()


def _int(name: str, default: int) -> int:
    try:
        return int(str(os.getenv(name, default)).strip())
    except (TypeError, ValueError):
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(str(os.getenv(name, default)).strip())
    except (TypeError, ValueError):
        return default


def _bool(name: str, default: bool = False) -> bool:
    raw = str(os.getenv(name, default)).strip().lower()
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    # مزود الموديل: gemini أو openai
    provider: str
    gemini_api_key: str
    gemini_model: str
    openai_api_key: str
    openai_model: str
    openai_base_url: str
    telegram_bot_token: str
    thinking_level: str

    # حدود الاستخدام
    max_image_mb: float
    max_input_chars: int
    history_turns: int
    session_ttl_minutes: int
    rate_limit_requests: int
    rate_limit_window_seconds: int

    # إعدادات النداء للموديل
    request_timeout_seconds: float
    max_output_tokens: int
    temperature: float

    # الويب
    web_host: str
    web_port: int
    trust_proxy: bool

    @property
    def active_model(self) -> str:
        return self.gemini_model if self.provider == "gemini" else self.openai_model

    @property
    def active_api_key(self) -> str:
        return self.gemini_api_key if self.provider == "gemini" else self.openai_api_key

    @property
    def is_configured(self) -> bool:
        return bool(self.active_api_key)

    def missing_key_message(self) -> str:
        if self.provider == "gemini":
            return "المفتاح مش متظبط. حط GEMINI_API_KEY في ملف .env وبعدين شغّل التطبيق تاني."
        return "المفتاح مش متظبط. حط OPENAI_API_KEY في ملف .env وبعدين شغّل التطبيق تاني."


def load_settings() -> Settings:
    provider = _str("MODEL_PROVIDER", "gemini").lower()
    if provider not in {"gemini", "openai"}:
        provider = "gemini"

    return Settings(
        provider=provider,
        gemini_api_key=_str("GEMINI_API_KEY"),
        gemini_model=_str("GEMINI_MODEL", "gemini-3.8-flash"),
        openai_api_key=_str("OPENAI_API_KEY"),
        openai_model=_str("OPENAI_MODEL", "gpt-4o-mini"),
        openai_base_url=_str("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
        telegram_bot_token=_str("TELEGRAM_BOT_TOKEN"),
        thinking_level=_str("THINKING_LEVEL", "LOW").upper(),
        max_image_mb=_float("MAX_IMAGE_MB", 6.0),
        max_input_chars=_int("MAX_INPUT_CHARS", 12000),
        history_turns=_int("HISTORY_TURNS", 12),
        session_ttl_minutes=_int("SESSION_TTL_MINUTES", 120),
        rate_limit_requests=_int("RATE_LIMIT_REQUESTS", 10),
        rate_limit_window_seconds=_int("RATE_LIMIT_WINDOW_SECONDS", 300),
        request_timeout_seconds=_float("REQUEST_TIMEOUT_SECONDS", 90.0),
        max_output_tokens=_int("MAX_OUTPUT_TOKENS", 3000),
        temperature=_float("TEMPERATURE", 0.4),
        web_host=_str("WEB_HOST", "0.0.0.0"),
        web_port=_int("WEB_PORT", 8000),
        trust_proxy=_bool("TRUST_PROXY", False),
    )
