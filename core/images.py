"""التحقق من الصور اللي الطالب بيبعتها."""

from __future__ import annotations

import base64

# الأنواع اللي الموديلات بتفهمها
SUPPORTED = {
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
    b"GIF87a": "image/gif",
    b"GIF89a": "image/gif",
}

MSG_TOO_BIG = "الصورة كبيرة أوي. صغّرها شوية أو خد سكرين شوت تاني وابعتها."
MSG_NOT_IMAGE = "الملف ده مش صورة. ابعتها PNG أو JPG."
MSG_EMPTY = "الصورة وصلت فاضية. جرّب تبعتها تاني."


class ImageError(ValueError):
    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


def sniff_mime(raw: bytes) -> str | None:
    for magic, mime in SUPPORTED.items():
        if raw.startswith(magic):
            return mime
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    if raw[4:8] == b"ftyp" and raw[8:12] in {b"heic", b"heix", b"mif1", b"heif"}:
        return "image/heic"
    return None


def prepare_image(raw: bytes, max_mb: float) -> dict:
    """بيرجّع {"mime":..., "data": base64} أو يرفع ImageError برسالة عربي."""
    if not raw:
        raise ImageError(MSG_EMPTY)
    if len(raw) > max_mb * 1024 * 1024:
        raise ImageError(MSG_TOO_BIG)
    mime = sniff_mime(raw)
    if not mime:
        raise ImageError(MSG_NOT_IMAGE)
    return {"mime": mime, "data": base64.b64encode(raw).decode("ascii")}


def prepare_image_from_data_url(data_url: str, max_mb: float) -> dict:
    """بيقبل data:image/png;base64,.... من المتصفح."""
    if not data_url:
        raise ImageError(MSG_EMPTY)
    if "," not in data_url:
        raise ImageError(MSG_NOT_IMAGE)
    _, _, encoded = data_url.partition(",")
    try:
        raw = base64.b64decode(encoded, validate=False)
    except Exception as exc:  # noqa: BLE001
        raise ImageError(MSG_NOT_IMAGE) from exc
    return prepare_image(raw, max_mb)
