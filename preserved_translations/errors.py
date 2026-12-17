"""What went wrong, in words a person who is not a programmer can act on.

explain(exc) gives one or two plain sentences: what happened and what to do
next. The technical text (class name and message) goes to the log, not into
the message box. API keys are never part of either: scrub() takes anything
that looks like one out of a text.
"""
from __future__ import annotations

import errno
import re

from .providers import retry

_KEY = re.compile(r"\b(sk-[A-Za-z0-9_\-]{8,}|xai-[A-Za-z0-9_\-]{8,}|AIza[A-Za-z0-9_\-]{12,}|"
                  r"gsk_[A-Za-z0-9_\-]{8,}|Bearer\s+[A-Za-z0-9._\-]{12,})")


class Stopped(BaseException):
    """The person pressed Stop (or closed the window) during a long job.
    Raised from a job's progress callback; not an Exception, so the places
    that carry on after an error do not carry on after this."""


STOPPED = "Stopped. What was finished is saved: press the same button again to go on from here."


def scrub(text: str) -> str:
    """The text with anything that looks like an API key replaced."""
    return _KEY.sub("[key hidden]", text or "")


def details(exc: BaseException) -> str:
    """The technical line for the log."""
    return scrub(f"{type(exc).__name__}: {exc}")[:2000]


def explain(exc: BaseException, service: str = "the translation service") -> str:
    """What happened and what to do, in plain words."""
    names = {c.__name__ for c in type(exc).__mro__}
    status = retry.status_of(exc)
    low = str(exc).lower()
    kind = retry.kind_of(exc)

    if names & {"PackageError", "UpdateError"}:  # already written for the person
        return str(exc)
    if any(w in low for w in retry.NO_CREDIT) or status == 402:
        return (f"The account for {service} has no credit left, or its limit is used up. Add credit or raise "
                "the limit on the service's website, then press the button again: work so far is saved.")
    if status == 401 or "AuthenticationError" in names or "no api key" in low or "api key not valid" in low \
            or "invalid api key" in low or "invalid x-api-key" in low:
        return (f"The key for {service} was not accepted, or none is set. Open Settings, paste the key again "
                "and save.")
    if status == 403 or "PermissionDeniedError" in names:
        return (f"The key for {service} is not allowed to use this model. Choose another model in Settings "
                "(\"Auto\" picks one that works), or check the account on the service's website.")
    if status == 404 or "NotFoundError" in names or "model_not_found" in low:
        return (f"{service[:1].upper() + service[1:]} does not know the chosen model. Open Settings and choose "
                "\"Auto\" or another model from the list.")
    if "localhost" in low or "127.0.0.1" in low or (names & {"APIConnectionError", "ConnectError"} and "local" in service):
        return ("The model on this computer did not answer. Start Ollama or LM Studio, load a model, and press "
                "the button again.")
    if status == 429 or "RateLimitError" in names:
        return (f"{service[:1].upper() + service[1:]} is sending answers more slowly than asked (rate limit) and "
                "stayed so after several waits. Work so far is saved: press the button again in a few minutes.")
    if kind == "busy":
        return (f"{service[:1].upper() + service[1:]} could not be reached, or is overloaded. Check the internet "
                "connection and press the button again: work so far is saved.")
    if "cut off" in low or "max_tokens" in low:
        return ("The model's answer was cut off because it was too long. In Settings, make \"characters per "
                "request\" smaller and press the button again.")
    if "declined" in low or "content filter" in low:
        return ("The model declined to translate this text. Press the button again, or choose another model in "
                "Settings.")
    if "JSONDecodeError" in names or "no json object" in low or "not complete json" in low:
        return ("The model's answer could not be read (it was not in the form asked for). Press the button "
                "again; if it happens again, choose another model in Settings.")
    if "tesseract" in low and ("not found" in low or "not installed" in low or "FileNotFoundError" in names):
        return ("The reading program Tesseract was not found on this computer. Install it (see \"Check setup\" "
                "in the app), then press the button again.")
    if isinstance(exc, OSError):
        if exc.errno == errno.ENOSPC:
            return "The disk is full. Free some space and press the button again: work so far is saved."
        if isinstance(exc, PermissionError) or exc.errno in (errno.EACCES, errno.EBUSY) \
                or getattr(exc, "winerror", None) in (5, 32, 33):
            name = getattr(exc, "filename", None)
            which = f" ({name})" if name else ""
            return (f"A file could not be written because another program has it open{which}. Close the PDF "
                    "or Word file if it is open in a viewer, and press the button again.")
        if isinstance(exc, FileNotFoundError):
            name = getattr(exc, "filename", None)
            return f"A file that is needed was not found: {name or exc}."
    if "ModuleNotFoundError" in names or "ImportError" in names:
        return f"A part of the program is missing ({getattr(exc, 'name', None) or exc}). Install the app again."
    return f"Something went wrong: {scrub(str(exc)) or type(exc).__name__}. Details are in the log below."
