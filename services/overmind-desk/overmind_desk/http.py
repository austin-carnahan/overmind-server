"""JSON over HTTP with the standard library. Errors carry a short reason,
never a response body (bodies can echo keys or paths)."""
import json
import urllib.error
import urllib.request


class ServiceError(Exception):
    """A service didn't answer, or refused the request."""


def request(url: str, *, headers: dict | None = None, method: str = "GET", body=None,
            timeout: float = 20.0):
    """Return (status, parsed JSON or None, response headers)."""
    data = None
    hdrs = {"Accept": "application/json", **(headers or {})}
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, _parse(raw), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, _parse(exc.read()), dict(exc.headers)
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise ServiceError(f"no answer ({type(reason).__name__})") from None


def get_json(url: str, *, headers: dict | None = None, timeout: float = 20.0):
    status, data, _ = request(url, headers=headers, timeout=timeout)
    if status != 200:
        raise ServiceError(f"HTTP {status}")
    return data


def _parse(raw: bytes):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None
