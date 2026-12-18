import os
import struct
import uuid
import zlib
from flask import current_app

ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_IMAGE_BYTES = 3 * 1024 * 1024  # 3 MB
MAX_IMAGE_DIMENSION = 4096
MAX_IMAGE_PIXELS = 4096 * 4096
UPLOAD_URL_PREFIX = "/static/uploads/streamers/"

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Strict whitelist of safe standard PNG rendering chunks (strips eXIf, tEXt, iTXt, zTXt, tIME, and unknown ancillary chunks).
_PNG_ALLOWED_CHUNKS = {
    b"IHDR", b"PLTE", b"IDAT", b"IEND",
    b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"sBIT", b"bKGD", b"pHYs", b"sPLT",
}
_PNG_VALID_COLOR_TYPES = {0, 2, 3, 4, 6}

_JPEG_SOF_MARKERS = {
    0xC0, 0xC1, 0xC2, 0xC3,
    0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB,
    0xCD, 0xCE, 0xCF,
}
_JPEG_STRIP_MARKERS = {0xE1, 0xED, 0xFE}  # APP1 (EXIF/XMP), APP13 (IPTC), COM

_WEBP_ALLOWED_CHUNKS = {b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ANIM", b"ANMF", b"ICCP"}


class UploadValidationError(ValueError):
    pass


def _validate_dimensions(width: int, height: int) -> None:
    if width < 1 or height < 1:
        raise UploadValidationError("Некорректные размеры изображения")
    if width > MAX_IMAGE_DIMENSION or height > MAX_IMAGE_DIMENSION:
        raise UploadValidationError(
            f"Размеры изображения не должны превышать {MAX_IMAGE_DIMENSION}×{MAX_IMAGE_DIMENSION} px"
        )
    if width * height > MAX_IMAGE_PIXELS:
        raise UploadValidationError("Слишком большое разрешение изображения")


def _validate_and_sanitize_png(data: bytes) -> bytes:
    if not data.startswith(_PNG_SIGNATURE) or len(data) < 33:
        raise UploadValidationError("Файл повреждён или не является корректным PNG")

    pos = 8
    total = len(data)
    saw_ihdr = False
    saw_idat = False
    saw_iend = False
    idat_parts = []
    out_chunks = [_PNG_SIGNATURE]

    while pos < total:
        if pos + 12 > total:
            raise UploadValidationError("Повреждённая структура чанков PNG")
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk_end = pos + 8 + length
        crc_end = chunk_end + 4
        if crc_end > total:
            raise UploadValidationError("Повреждённый или обрезанный PNG-файл")

        chunk_payload = data[pos + 8 : chunk_end]
        stored_crc = struct.unpack(">I", data[chunk_end:crc_end])[0]
        calc_crc = zlib.crc32(ctype + chunk_payload) & 0xFFFFFFFF
        if stored_crc != calc_crc:
            raise UploadValidationError("Неверная контрольная сумма PNG")

        if not saw_ihdr:
            if ctype != b"IHDR" or length != 13:
                raise UploadValidationError("Некорректный заголовок IHDR в PNG")
            width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(">IIBBBBB", chunk_payload)
            _validate_dimensions(width, height)
            if color_type not in _PNG_VALID_COLOR_TYPES or bit_depth not in {1, 2, 4, 8, 16}:
                raise UploadValidationError("Неподдерживаемый формат цвета PNG")
            if comp != 0 or filt != 0 or interlace not in {0, 1}:
                raise UploadValidationError("Некорректные параметры сжатия PNG")
            saw_ihdr = True
        elif ctype == b"IHDR":
            raise UploadValidationError("Обнаружен дублирующий заголовок IHDR в PNG")

        if ctype == b"IDAT":
            saw_idat = True
            idat_parts.append(chunk_payload)

        if ctype in _PNG_ALLOWED_CHUNKS:
            out_chunks.append(data[pos:crc_end])

        pos = crc_end
        if ctype == b"IEND":
            if length != 0:
                raise UploadValidationError("Некорректный завершающий чанк PNG")
            saw_iend = True
            if pos != total:
                raise UploadValidationError("Обнаружены лишние данные после конца PNG")
            break

    if not (saw_ihdr and saw_idat and saw_iend):
        raise UploadValidationError("PNG-файл неполный или повреждён")

    # Verify zlib stream integrity (bounded decompression to guard against decompression bombs).
    try:
        decomp = zlib.decompressobj()
        max_decomp = MAX_IMAGE_PIXELS * 4 + MAX_IMAGE_DIMENSION * 4
        decompressed = decomp.decompress(b"".join(idat_parts), max_decomp + 1)
        if len(decompressed) > max_decomp or decomp.unconsumed_tail:
            raise UploadValidationError("Слишком большой объём распакованных данных PNG")
    except zlib.error as exc:
        raise UploadValidationError("Повреждённый поток данных IDAT в PNG") from exc

    return b"".join(out_chunks)


def _validate_and_sanitize_jpeg(data: bytes) -> bytes:
    total = len(data)
    if total < 4 or not data.startswith(b"\xff\xd8"):
        raise UploadValidationError("Файл повреждён или не является корректным JPEG")

    pos = 2
    dims = None
    out = [b"\xff\xd8"]

    while pos < total:
        if data[pos] != 0xFF:
            raise UploadValidationError("Повреждённая структура маркеров JPEG")
        while pos < total and data[pos] == 0xFF:
            pos += 1
        if pos >= total:
            raise UploadValidationError("Обрезанный JPEG-файл")
        marker = data[pos]
        pos += 1

        if marker == 0xD9:  # EOI before SOS -> invalid image
            raise UploadValidationError("JPEG не содержит данных изображения")
        if marker == 0x01 or (0xD0 <= marker <= 0xD7):
            out.append(bytes([0xFF, marker]))
            continue

        if pos + 2 > total:
            raise UploadValidationError("Повреждённый сегмент JPEG")
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > total:
            raise UploadValidationError("Некорректная длина сегмента JPEG")
        seg_body = data[pos : pos + seg_len]

        if marker in _JPEG_SOF_MARKERS:
            if seg_len < 7:
                raise UploadValidationError("Повреждённый заголовок SOF в JPEG")
            height, width = struct.unpack(">HH", data[pos + 3 : pos + 7])
            _validate_dimensions(width, height)
            dims = (width, height)

        if marker == 0xDA:  # Start of Scan (SOS)
            if dims is None:
                raise UploadValidationError("JPEG не содержит заголовка размеров (SOF)")
            out.append(bytes([0xFF, marker]) + seg_body)
            scan_start = pos + seg_len
            # Walk entropy-coded data to locate real EOI, stripping APP1/APP13/COM and validating any SOF
            # that may appear in progressive JPEGs after the first SOS.
            idx = scan_start
            chunk_start = scan_start
            eoi_end = None
            while idx < total - 1:
                if data[idx] == 0xFF:
                    nxt = data[idx + 1]
                    if nxt == 0x00 or (0xD0 <= nxt <= 0xD7):
                        idx += 2
                        continue
                    if nxt == 0xFF:
                        idx += 1
                        continue
                    if nxt == 0xD9:
                        eoi_end = idx + 2
                        out.append(data[chunk_start:eoi_end])
                        break
                    if nxt in {0xC4, 0xDB, 0xDD, 0xDA} or nxt in _JPEG_SOF_MARKERS or (0xE0 <= nxt <= 0xEF) or nxt == 0xFE:
                        if idx + 4 > total:
                            raise UploadValidationError("Обрезанный сегмент внутри JPEG")
                        sub_len = struct.unpack(">H", data[idx + 2 : idx + 4])[0]
                        if sub_len < 2 or idx + 2 + sub_len > total:
                            raise UploadValidationError("Повреждённый сегмент внутри JPEG")
                        if nxt in _JPEG_SOF_MARKERS:
                            if sub_len < 7:
                                raise UploadValidationError("Повреждённый заголовок SOF в JPEG")
                            sub_h, sub_w = struct.unpack(">HH", data[idx + 5 : idx + 9])
                            _validate_dimensions(sub_w, sub_h)
                        seg_end = idx + 2 + sub_len
                        if nxt in _JPEG_STRIP_MARKERS:
                            # Flush entropy data up to this segment and skip the metadata segment.
                            if idx > chunk_start:
                                out.append(data[chunk_start:idx])
                            chunk_start = seg_end
                        idx = seg_end
                        continue
                    raise UploadValidationError("Недопустимый маркер в данных JPEG")
                idx += 1

            if eoi_end is None:
                raise UploadValidationError("Отсутствует маркер окончания JPEG (EOI)")
            if eoi_end != total:
                raise UploadValidationError("Обнаружены лишние данные после конца JPEG")
            return b"".join(out)

        if marker not in _JPEG_STRIP_MARKERS:
            out.append(bytes([0xFF, marker]) + seg_body)
        pos += seg_len

    raise UploadValidationError("JPEG-файл неполный или повреждён")


def _validate_and_sanitize_webp(data: bytes) -> bytes:
    total = len(data)
    if total < 20 or not data.startswith(b"RIFF") or data[8:12] != b"WEBP":
        raise UploadValidationError("Файл повреждён или не является корректным WEBP")

    riff_size = struct.unpack("<I", data[4:8])[0]
    if riff_size + 8 != total:
        raise UploadValidationError("Некорректный размер контейнера WEBP или лишние данные в конце файла")

    pos = 12
    dims = None
    has_image_data = False
    kept_chunks = []

    while pos < total:
        if pos + 8 > total:
            raise UploadValidationError("Повреждённый чанк WEBP")
        fourcc = data[pos : pos + 4]
        chunk_size = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        padded_size = chunk_size + (chunk_size & 1)
        chunk_end = pos + 8 + chunk_size
        next_pos = pos + 8 + padded_size
        if chunk_end > total or next_pos > total:
            raise UploadValidationError("Обрезанный чанк WEBP")
        payload = data[pos + 8 : chunk_end]

        if fourcc == b"VP8 ":
            if chunk_size < 10 or (payload[0] & 0x01) != 0 or payload[3:6] != b"\x9d\x01\x2a":
                raise UploadValidationError("Повреждённый кадр VP8 в WEBP")
            w_raw, h_raw = struct.unpack("<HH", payload[6:10])
            frame_dims = (w_raw & 0x3FFF, h_raw & 0x3FFF)
            _validate_dimensions(*frame_dims)
            dims = frame_dims
            has_image_data = True
        elif fourcc == b"VP8L":
            if chunk_size < 5 or payload[0] != 0x2F:
                raise UploadValidationError("Повреждённый кадр VP8L в WEBP")
            bits = struct.unpack("<I", payload[1:5])[0]
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
            _validate_dimensions(width, height)
            dims = (width, height)
            has_image_data = True
        elif fourcc == b"ANMF":
            if chunk_size < 16:
                raise UploadValidationError("Повреждённый кадр ANMF в WEBP")
            width = 1 + int.from_bytes(payload[6:9], "little")
            height = 1 + int.from_bytes(payload[9:12], "little")
            _validate_dimensions(width, height)
            has_image_data = True
        elif fourcc == b"VP8X":
            if chunk_size != 10:
                raise UploadValidationError("Повреждённый заголовок VP8X в WEBP")
            width = 1 + int.from_bytes(payload[4:7], "little")
            height = 1 + int.from_bytes(payload[7:10], "little")
            _validate_dimensions(width, height)
            dims = (width, height)
            # Clear EXIF (bit 3) and XMP (bit 2) flags since those metadata chunks are stripped.
            clean_flags = payload[0] & ~0x0C
            payload = bytes([clean_flags]) + payload[1:]
            kept_chunks.append(fourcc + struct.pack("<I", chunk_size) + payload)
            pos = next_pos
            continue

        if fourcc in _WEBP_ALLOWED_CHUNKS:
            kept_chunks.append(data[pos:next_pos])
        pos = next_pos

    if dims is None or not has_image_data:
        raise UploadValidationError("WEBP не содержит корректного заголовка или данных изображения")

    body = b"WEBP" + b"".join(kept_chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def validate_and_sanitize_image(data: bytes, ext: str) -> bytes:
    """Validates image container integrity, dimensions, absence of trailing polyglot data, and strips EXIF/text metadata."""
    if ext == ".png":
        return _validate_and_sanitize_png(data)
    if ext in {".jpg", ".jpeg"}:
        return _validate_and_sanitize_jpeg(data)
    if ext == ".webp":
        return _validate_and_sanitize_webp(data)
    raise UploadValidationError("Допустимы только изображения PNG, JPG или WEBP")


def _upload_dir() -> str:
    path = os.path.join(current_app.root_path, "static", "uploads", "streamers")
    os.makedirs(path, exist_ok=True)
    return path


def read_validated_image(file_storage) -> tuple[str, bytes]:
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

    return ext, validate_and_sanitize_image(data, ext)


def save_streamer_image(file_storage, kind: str) -> str:
    ext, sanitized = read_validated_image(file_storage)
    safe_kind = "avatar" if kind == "avatar" else "banner"
    out_name = f"{safe_kind}_{uuid.uuid4().hex}{ext}"
    out_path = os.path.join(_upload_dir(), out_name)
    with open(out_path, "wb") as fp:
        fp.write(sanitized)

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
