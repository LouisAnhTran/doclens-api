"""Checks uploaded files by their content, never by their name."""

import io

from fastapi import HTTPException, UploadFile
from PIL import Image
from pypdf import PdfReader

from app.config import get_settings

EXTENSIONS = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}
MAX_PIXELS = 50_000_000


def detect_type(data: bytes) -> str | None:
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def count_pages(data: bytes, mime_type: str) -> int:
    """Raises ValueError with a message for the user when the file cannot be read."""
    try:
        if mime_type == "application/pdf":
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise ValueError("The PDF is password-protected.")
            return len(reader.pages)
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as image:
            if image.width * image.height > MAX_PIXELS:
                raise ValueError("The image is too large.")
            image.verify()
        return 1
    except ValueError as error:
        if str(error).startswith(("The PDF is", "The image is")):
            raise
        raise ValueError("The file is damaged or unreadable.") from error
    except Exception as error:
        raise ValueError("The file is damaged or unreadable.") from error


async def read_upload(upload: UploadFile) -> tuple[bytes, str]:
    limit = get_settings().max_file_bytes
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"The file is larger than {limit // (1024 * 1024)} MB.")
    mime_type = detect_type(data)
    if mime_type is None:
        raise HTTPException(415, "Only PDF, PNG and JPG files are supported.")
    return data, mime_type
