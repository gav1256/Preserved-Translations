"""Asking again when the service is busy. One place for every back-end: the
SDKs' errors are told apart by HTTP status and class name, so nothing here
imports an SDK.

busy   rate limit, overload, timeout, dropped connection: wait and ask again
fatal  wrong key, no credit, unknown model, bad request: asking again cannot help
other  anything else (a refusal, a cut-off reply): the caller decides
"""
from __future__ import annotations

import random
import time

TRIES = 8           # in all; the waits add up to about ten minutes
FIRST_WAIT = 5.0    # seconds, doubled each time
LONGEST_WAIT = 300.0

BUSY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}
FATAL_STATUS = {400, 401, 402, 403, 404, 413, 422}
BUSY_NAMES = {"RateLimitError", "APITimeoutError", "APIConnectionError", "InternalServerError", "OverloadedError",
              "ServiceUnavailableError", "DeadlineExceededError", "ConnectError", "ConnectTimeout", "ReadTimeout",
              "ReadError", "WriteError", "WriteTimeout", "PoolTimeout", "RemoteProtocolError", "TimeoutException",
              "NetworkError", "ConnectionError", "TimeoutError", "IncompleteRead"}
FATAL_NAMES = {"AuthenticationError", "PermissionDeniedError", "NotFoundError", "BadRequestError",
               "UnprocessableEntityError"}
NO_CREDIT = ("insufficient_quota", "billing", "credit balance", "exceeded your current quota")


def status_of(exc: BaseException) -> int | None:
    for obj in (exc, getattr(exc, "response", None)):
        s = getattr(obj, "status_code", None)
        if isinstance(s, int):
            return s
    return None


def kind_of(exc: BaseException) -> str:
    """'busy', 'fatal' or 'other' (see the module text)."""
    names = {c.__name__ for c in type(exc).__mro__}
    status = status_of(exc)
    if any(w in str(exc).lower() for w in NO_CREDIT) and (status in (429, 402, 403) or names & BUSY_NAMES):
        return "fatal"  # "quota" comes as a rate limit, but waiting does not refill an account
    if status in BUSY_STATUS or (status is None and names & BUSY_NAMES) \
            or isinstance(exc, (ConnectionError, TimeoutError)):
        return "busy"
    if status in FATAL_STATUS or names & FATAL_NAMES:
        return "fatal"
    return "other"


def asked_wait(exc: BaseException) -> float | None:
    """Seconds the service asked us to wait (Retry-After), when it said."""
    headers = getattr(getattr(exc, "response", None), "headers", None)
    try:
        v = headers.get("retry-after") if headers is not None else None
        return max(0.0, float(v)) if v is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


def with_retries(fn, tries: int = TRIES, sleep=None, say=print, what: str = "the translation service"):
    """fn() with waits when the service is busy (see kind_of). The last
    error is raised when it is still busy after `tries`; any other error is
    raised at once."""
    sleep = sleep or time.sleep
    for n in range(tries):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 - told apart below
            if kind_of(e) != "busy" or n == tries - 1:
                raise
            wait = asked_wait(e)
            if wait is None:
                wait = min(LONGEST_WAIT, FIRST_WAIT * 2 ** n) * random.uniform(0.8, 1.2)
            wait = min(wait, LONGEST_WAIT)
            say(f"  {what} is busy or not reachable ({type(e).__name__}); waiting {wait:.0f} s, "
                f"then asking again ({n + 2} of {tries})", flush=True)
            sleep(wait)
