import base64
import binascii
import re
from contextvars import ContextVar
from dataclasses import dataclass


MAX_UPLOAD_BYTES = 8_000_000
MAX_JSON_BYTES = 4 * ((MAX_UPLOAD_BYTES + 2) // 3) + 32_768


@dataclass(frozen=True)
class Upload:
    name: str
    data: bytes


current_upload: ContextVar[Upload | None] = ContextVar("agroarth_upload", default=None)


def validate_upload(payload: object) -> Upload:
    if not isinstance(payload, dict):
        raise ValueError("Choose a PDF to attach.")
    name = payload.get("name")
    encoded = payload.get("data")
    if (not isinstance(name, str) or not re.fullmatch(r"[^/\\\x00-\x1f]{1,145}\.pdf", name, re.I)
            or not isinstance(encoded, str)):
        raise ValueError("Only PDF attachments are accepted.")
    if len(encoded) > 4 * ((MAX_UPLOAD_BYTES + 2) // 3):
        raise ValueError("The PDF exceeds the 8 MB limit.")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError("This attachment could not be decoded.") from error
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("The PDF exceeds the 8 MB limit.")
    if not re.match(rb"%PDF-[12]\.\d(?:\r|\n)", data) or not data.rstrip().endswith(b"%%EOF"):
        raise ValueError("This file does not have a valid PDF header and end marker.")
    return Upload(name, data)
