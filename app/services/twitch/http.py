import threading

import requests
from requests.adapters import HTTPAdapter

_ORIG_REQUESTS_FUNCS = {
    "get": requests.get,
    "post": requests.post,
    "patch": requests.patch,
    "delete": requests.delete,
    "put": requests.put,
}

_SESSION_LOCK = threading.Lock()
_POOLED_SESSION: requests.Session | None = None


def get_http_session() -> requests.Session:
    """Returns a process-wide pooled requests.Session for persistent HTTPS connections."""
    global _POOLED_SESSION
    if _POOLED_SESSION is None:
        with _SESSION_LOCK:
            if _POOLED_SESSION is None:
                sess = requests.Session()
                adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20)
                sess.mount("https://", adapter)
                sess.mount("http://", adapter)
                _POOLED_SESSION = sess
    return _POOLED_SESSION


def http_request(method: str, url: str, *, requests_mod=None, timeout: float = 10, **kwargs):
    """Executes an HTTP call using a pooled Session unless `requests.<method>` was monkeypatched in tests."""
    m = method.lower()
    mod = requests_mod if requests_mod is not None else requests
    fn = getattr(mod, m)
    orig = _ORIG_REQUESTS_FUNCS.get(m)
    if orig is not None and fn is not orig:
        return fn(url, timeout=timeout, **kwargs)
    return get_http_session().request(m.upper(), url, timeout=timeout, **kwargs)
