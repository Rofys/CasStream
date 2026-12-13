import math
from urllib.parse import urlparse

INT32_MAX = 2_147_483_647
INT64_MAX = 9_223_372_036_854_775_807


def parse_strict_int(
    value,
    label: str = "Значение",
    *,
    min_value: int | None = None,
    max_value: int | None = None,
    exc_cls=ValueError,
) -> int:
    """Parses an integer strictly, rejecting booleans, non-integer floats, and out-of-range values."""
    if isinstance(value, bool) or value is None:
        raise exc_cls(f"{label} должно быть целым числом")
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise exc_cls(f"{label} должно быть целым числом")
        parsed = int(value)
    elif isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise exc_cls(f"{label} должно быть целым числом")
        try:
            parsed = int(raw)
        except ValueError:
            raise exc_cls(f"{label} должно быть целым числом")
    else:
        raise exc_cls(f"{label} должно быть целым числом")

    if min_value is not None and parsed < min_value:
        if min_value == 1:
            raise exc_cls(f"{label} должно быть положительным")
        raise exc_cls(f"{label} должно быть не меньше {min_value}")
    if max_value is not None and parsed > max_value:
        raise exc_cls(f"{label} не должно превышать {max_value}")
    return parsed


def validate_safe_url(value: str | None, *, max_length: int = 500, label: str = "URL", exc_cls=ValueError) -> str:
    """Validates an optional image/link URL (allows relative /path or http(s)://)."""
    if value is None:
        return ""
    raw = str(value).strip()
    if not raw:
        return ""
    if len(raw) > max_length:
        raise exc_cls(f"{label} не должен превышать {max_length} символов")
    if raw.startswith("/") and not raw.startswith("//") and "\\" not in raw:
        return raw
    parsed = urlparse(raw)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return raw
    raise exc_cls(f"Некорректный формат {label} (допустимы http://, https:// или относительный путь)")
