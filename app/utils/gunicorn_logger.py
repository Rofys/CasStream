import re

try:
    from gunicorn.glogging import Logger as _BaseGunicornLogger
except ImportError:  # pragma: no cover - gunicorn not required in dev/test venvs
    class _BaseGunicornLogger:  # type: ignore[no-redef]
        def atoms(self, resp, req, environ, request_time):
            return {}

_TOKEN_QUERY_RE = re.compile(r"([?&]token=)[^&\s\"']+", flags=re.IGNORECASE)


def redact_sensitive_query(text: str) -> str:
    """Masks secret query tokens (e.g., OBS overlay ?token=...) before writing access logs."""
    if not text or "token=" not in text.lower():
        return text
    return _TOKEN_QUERY_RE.sub(r"\1REDACTED", text)


class RedactingGunicornLogger(_BaseGunicornLogger):
    """Gunicorn logger that redacts ?token= from access log entries."""

    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        for key in ("r", "q", "U", "f"):
            val = atoms.get(key)
            if isinstance(val, str):
                atoms[key] = redact_sensitive_query(val)
        return atoms
