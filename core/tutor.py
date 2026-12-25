"""المحرّك التعليمي المشترك: ذاكرة المحادثة + قرار (تلميح ولا حل) + نداء الموديل."""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Sequence

from .config import Settings
from .providers import ProviderError, generate_reply

logger = logging.getLogger(__name__)

MAX_SESSIONS = 3000
IMAGE_NOTE = "[الطالب بعت صورة من المسألة أو من الشاشة]"
EMPTY_TEXT_NOTE = "(مفيش نص، بص على الصورة)"

NO_CODE_REPLY = (
    "مستني منك الكود يا بطل 🙂\n"
    "اكتب الكود اللي كتبته (حتى لو ناقص أو فيه غلط)، أو ابعت صورة من الشاشة أو من المسألة.\n"
    "وبعدين دوس «اشرحلي» وأنا أقولك الغلط فين وليه."
)

NO_LESSON_CONTENT = (
    "تمام يا بطل، ابعتلي الفصل نفسه 🙂\n"
    "صورة من صفحة الفصل، أو انسخ نصه وابعتهولي.\n"
    "لما أشوفه هشرحلك الفكرة، والحل خطوة خطوة، وليه كده."
)

# كلمة "فصل" أو "درس" لوحدها (مش جوّه كلمة زي "المدرسة")
LESSON_RE = re.compile(
    r"(?:^|[\s،.:!؟\"'«(])(?:[وفبلك]?ال)?(?:فصل|درس|وحده|وحدة)(?=[\s،.:!؟\"»)]|$)",
    re.IGNORECASE,
)
LESSON_EN_RE = re.compile(r"\b(chapter|lesson|unit)\b", re.IGNORECASE)


def is_lesson_request(text: str) -> bool:
    """الطالب بيتكلم عن فصل/درس؟ (حتى لو كتب الاسم بس)"""
    t = (text or "").strip()
    if not t:
        return False
    return bool(LESSON_RE.search(t) or LESSON_EN_RE.search(t))


@dataclass
class Turn:
    role: str  # "user" أو "assistant"
    text: str


@dataclass
class Session:
    key: str
    turns: list[Turn] = field(default_factory=list)
    attempts: int = 0
    last_seen: float = field(default_factory=time.time)


@dataclass
class TutorResult:
    answer: str
    stage: str  # hint | solution | no_code
    attempts: int


class SessionStore:
    """ذاكرة في الرام لكل مستخدم/جلسة. بتتصفّر بأمر /new أو زرار «جلسة جديدة»."""

    def __init__(self, ttl_minutes: int):
        self.ttl_seconds = max(1, ttl_minutes) * 60
        self._sessions: dict[str, Session] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Session:
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            session = self._sessions.get(key)
            if session is None:
                session = Session(key=key)
                self._sessions[key] = session
            session.last_seen = now
            return session

    def reset(self, key: str) -> None:
        with self._lock:
            self._sessions.pop(key, None)

    def snapshot(self, key: str) -> list[dict]:
        session = self.get(key)
        return [{"role": turn.role, "text": turn.text} for turn in session.turns]

    def _prune_locked(self, now: float) -> None:
        expired = [k for k, s in self._sessions.items() if now - s.last_seen > self.ttl_seconds]
        for key in expired:
            self._sessions.pop(key, None)
        if len(self._sessions) > MAX_SESSIONS:
            oldest = sorted(self._sessions.values(), key=lambda s: s.last_seen)
            for session in oldest[: len(self._sessions) - MAX_SESSIONS]:
                self._sessions.pop(session.key, None)


class Tutor:
    """واجهة واحدة للبوت والموقع: reply() بيرجّع الشرح."""

    def __init__(self, settings: Settings, store: SessionStore | None = None):
        self.settings = settings
        self.store = store or SessionStore(settings.session_ttl_minutes)

    def _model_messages(self, session: Session, user_text: str) -> list[dict]:
        history = session.turns[-self.settings.history_turns :]
        messages = [{"role": turn.role, "text": turn.text} for turn in history]
        messages.append({"role": "user", "text": user_text})
        return messages

    async def reply(
        self,
        key: str,
        text: str,
        images: Sequence[dict] = (),
        force_solution: bool = False,
        force_lesson: bool = False,
    ) -> TutorResult:
        text = (text or "").strip()[: self.settings.max_input_chars]
        session = self.store.get(key)

        if not text and not images:
            return TutorResult(answer=NO_CODE_REPLY, stage="no_code", attempts=session.attempts)

        lesson_intent = (not force_solution) and (
            force_lesson or is_lesson_request(text)
        )
        # كتب اسم الفصل بس، من غير صورة ولا نص
        if lesson_intent and not force_lesson and not images and len(text) <= 140:
            return TutorResult(
                answer=NO_LESSON_CONTENT, stage="lesson", attempts=session.attempts
            )

        if force_solution:
            stage = "solution"
        elif lesson_intent:
            stage = "lesson"
        elif session.attempts == 0:
            stage = "hint"
        else:
            stage = "solution"

        user_note = text or EMPTY_TEXT_NOTE
        if images:
            user_note = f"{user_note}\n{IMAGE_NOTE}".strip()
            if len(images) > 1:
                user_note = f"{user_note} (عدد الصور: {len(images)})"

        messages = self._model_messages(session, user_note)

        try:
            answer = await generate_reply(self.settings, messages, list(images), stage)
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("unexpected provider failure")
            raise ProviderError(
                "حصلت مشكلة وأنا بجهز الشرح. جرّب تاني بعد لحظات.",
                detail=str(exc),
            ) from exc

        session.turns.append(Turn(role="user", text=user_note))
        session.turns.append(Turn(role="assistant", text=answer))
        session.attempts += 1
        # منخلي الذاكرة متكبرش
        if len(session.turns) > self.settings.history_turns * 2:
            session.turns = session.turns[-self.settings.history_turns * 2 :]
        session.last_seen = time.time()

        return TutorResult(answer=answer, stage=stage, attempts=session.attempts)
