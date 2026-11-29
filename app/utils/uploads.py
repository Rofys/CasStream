import os
import uuid
from flask import current_app

ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_IMAGE_BYTES = 3 * 1024 * 1024  # 3 MB
UPLOAD_URL_PREFIX = "/static/uploads/streamers/"


class UploadValidationError(ValueError):
    pass


def _has_valid_image_header(data: bytes, ext: str) -> bool:
    if len(data) < 12:
        return False
    if ext == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in {".jpg", ".jpeg"}:
        return data.startswith(b"\xff\xd8\xff")
    if ext == ".webp":
        return data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    return False


def _upload_dir() -> str:
    path = os.path.join(current_app.root_path, "static", "uploads", "streamers")
    os.makedirs(path, exist_ok=True)
    return path


def save_streamer_image(file_storage, kind: str) -> str:
    if file_storage is None or not getattr(file_storage, "filename", ""):
        raise UploadValidationError("Файл не выбран")

    filename = file_storage.filename
    _, ext = os.path.splitext(filename)
    ext = ext.lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise UploadValidationError("Допустимы только изображения PNG, JPG или WEBP")

    stream = file_storage.stream
    stream.seek(0)
    data = stream.read(MAX_IMAGE_BYTES + 1)
    if not data:
        raise UploadValidationError("Пустой файл")
    if len(data) > MAX_IMAGE_BYTES:
        raise UploadValidationError("Размер файла не должен превышать 3 МБ")
    if not _has_valid_image_header(data, ext):
        raise UploadValidationError("Файл повреждён или не соответствует формату изображения")

    safe_kind = "avatar" if kind == "avatar" else "banner"
    out_name = f"{safe_kind}_{uuid.uuid4().hex}{ext}"
    out_path = os.path.join(_upload_dir(), out_name)
    with open(out_path, "wb") as fp:
        fp.write(data)

    return f"{UPLOAD_URL_PREFIX}{out_name}"


def remove_uploaded_image(url: str | None) -> None:
    if not url or not str(url).startswith(UPLOAD_URL_PREFIX):
        return
    name = os.path.basename(str(url))
    if not name or name in {".", ".."}:
        return
    target = os.path.join(_upload_dir(), name)
    if os.path.isfile(target):
        try:
            os.remove(target)
        except OSError:
            pass
