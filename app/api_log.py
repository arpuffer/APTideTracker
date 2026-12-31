"""Private, rotating HTTP diagnostics for Tide Tracker."""
import datetime as dt
from http.cookies import CookieError, SimpleCookie
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import sys
import time
import traceback
from urllib.parse import quote, quote_plus, urlencode

from runtime import INSTALLED

DIRECTORY = (Path("/var/log/aptidetracker") if INSTALLED else
             Path.home() / ".local/state/aptidetracker")
MAX_BYTES = 5 * 1024 * 1024
BODY_LIMIT = 64 * 1024
MASK = "[REDACTED]"
PRIVATE = re.compile(
    r"appid|api[-_]?key|authorization|cookie|password|passwd|token|secret|signature|credential", re.I)
# Also protect credentials echoed by an endpoint in a URL or error message.
FIELD = re.compile(
    r"""(["']?(?:%s)["']?\s*[:=]\s*)""" % PRIVATE.pattern
    + r"""("(?:[^"\\]|\\.)*"|'[^']*'|[^&,;\s}]+)""", re.I)


class PrivateHandler(RotatingFileHandler):
    """Create each file with owner-only access regardless of the caller's umask."""

    def _open(self):
        """Use the same permissions on the initial file and after rollover."""
        fd = os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        os.fchmod(fd, 0o600)
        return os.fdopen(fd, "a", encoding="utf-8")

    def handleError(self, record):
        """Avoid the default logging traceback, which may repeat record content."""
        raise


def redact(text, secrets):
    """Remove raw and encoded copies of known secrets before truncating."""
    for secret in sorted(secrets, key=len, reverse=True):
        for value in (secret, quote(secret, safe=""), quote_plus(secret), json.dumps(secret)[1:-1]):
            text = text.replace(value, MASK)
    text = re.sub(r"(?i)\b(Bearer|Basic)\s+[^\s,;\"']+", r"\1 [REDACTED]", text)
    return FIELD.sub(lambda match: match[1] + ('"' + MASK + '"' if match[2].startswith('"') else MASK), text)


def record(url, params, headers, response, attempt, started, error=None):
    """Log one attempt. Diagnostics must never prevent a retry or dashboard update."""
    if error is None and os.environ.get("APTIDETRACKER_API_DEBUG") != "1":
        return
    entry = None
    duration = round((time.monotonic() - started) * 1000)
    try:
        if response is None:
            response = getattr(error, "response", None)
        request = getattr(response, "request", None) or getattr(error, "request", None)
        sent = request.headers if request is not None else (headers or {})
        received = response.headers if response is not None else {}
        secrets = set()
        for mapping in (params, sent, received):
            for name, value in mapping.items():
                if PRIVATE.search(name) and value:
                    secrets.add(str(value))
                    if "authorization" in name.lower():
                        secrets.add(value.split()[-1])
                    if "cookie" in name.lower():
                        try:
                            cookies = SimpleCookie(value)
                        except CookieError:
                            continue
                        secrets.update(c.value for c in cookies.values() if c.value)

        def clean(mapping):
            """Preserve useful field names while masking authentication values."""
            return {k: MASK if PRIVATE.search(k) else redact(str(v), secrets)
                    for k, v in mapping.items()}

        details = {
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
            "level": "ERROR" if error else "DEBUG",
            "service": "NOAA" if "product" in params else "OpenWeather",
            "attempt": attempt,
            "duration_ms": duration,
            "request": {
                "method": request.method if request is not None else "GET",
                "url": redact(request.url if request is not None else url + "?" + urlencode(params), secrets),
                "params": clean(params),
                "headers": clean(sent),
            },
            "response": None,
        }
        if response is not None:
            body = redact(response.text, secrets).encode("utf-8")
            details["response"] = {
                "status": response.status_code,
                "reason": redact(response.reason or "", secrets),
                "headers": clean(received),
                "body": body[:BODY_LIMIT].decode("utf-8", errors="ignore"),
                "truncated": len(body) > BODY_LIMIT,
            }
        if error is not None:
            details["error"] = {
                "type": type(error).__name__,
                "message": redact(str(error), secrets),
                "traceback": [f"{frame.filename}:{frame.lineno} in {frame.name}"
                              for frame in traceback.extract_tb(error.__traceback__)],
            }
        entry = details
        DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
        handler = PrivateHandler(DIRECTORY / "api-errors.log", maxBytes=MAX_BYTES,
                                 backupCount=5, encoding="utf-8")
        try:
            message = json.dumps(entry, ensure_ascii=False)
            handler.emit(logging.LogRecord("api", logging.ERROR, "", 0, message, (), None))
        finally:
            handler.close()
        entry["log_path"] = str(DIRECTORY / "api-errors.log")
    except Exception:
        print("Could not write API diagnostics.", file=sys.stderr)
    return entry
