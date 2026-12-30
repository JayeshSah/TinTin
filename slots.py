"""Which model is next when one is at its limit or does not answer. Only the rules: no engine, no window, no network.

Two lists belong to the owner: `brain` (plans, talks, uses tools) and `eyes` (looks at a picture). The order counts, and being on the list is the
consent that the data may go to this maker.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, NamedTuple

WAITS = (120, 600, 1800, 3600, 3 * 3600)  # seconds, when nobody says when it is over: longer each time
LEAST_S = 20
RETRY_S = 10
FAR_S = 40 * 86400  # an end further away is misread
SAME_MAKER = {"claude-call": "anthropic", "claude-agent": "anthropic"}  # one company and mostly one plan


class Trouble(NamedTuple):
    kind: str     # limit, outage or sign-in
    until: float  # 0 = not known


def maker(model: str) -> str:
    first = model.split("/")[0]
    return SAME_MAKER.get(first, first)


# --- what kind of error it is ---------------------------------------------------------------
TYPES = {**dict.fromkeys(("provider.rate-limit", "provider.quota", "provider.free-limit", "provider.go-limit", "provider.chatgpt-limit", "provider.chatgpt-workspace-limit", "rate_limit", "billing_error"), "limit"),
         **dict.fromkeys(("provider.timeout", "provider.transport", "provider.internal", "server_error"), "outage"),
         **dict.fromkeys(("provider.auth", "authentication_failed", "oauth_org_not_allowed", "account_on_hold", "cloud_credential_error"), "sign-in")}
BILLING = re.compile(r"credit balance|quota", re.I)  # the only limits that come as "your request is wrong"
ORDINARY = {"permission.rejected", "tool.execution", "output-limit", "max_output_tokens", "model_not_found"}  # their text can repeat anything
SCREENING = re.compile(r"(?:screening|moderation|safety (?:check|service)) is (?:temporarily |currently )?unavailable", re.I)
TOO_LONG = re.compile(r"context[- _]?(?:length|window|limit)|maximum context|(?:prompt|input|request) (?:is )?too (?:long|large)", re.I)
WORDS = [("limit", re.compile(r"(?:^|status |code |HTTP |error )429\b|(?:hit|reached) your (?:[\w-]+ )?limit|^(?:free |model )?limit reached|too many requests|rate[- _]?limit|(?:usage|hour|daily|weekly|monthly|spend(?:ing)?|session|request) limit|insufficient[- _](?:quota|balance|credits?)|quota[- _]?(?:exceeded|reached|exhausted)|exceeded your (?:current )?quota"
                              r"|\bquota\b$|credit balance|out of credits|payment required|budget exceeded", re.I)),
         ("sign-in", re.compile(r"(?:^|status |code |HTTP |error )401\b|unauthori[sz]ed|(?:token|login|session|sign-in|credentials?) (?:has |have |is )?expired|(?:invalid|incorrect) (?:x-)?api[- _]?key|authentication[- _](?:error|failed)|please (?:run /login|sign in)|not signed in", re.I)),
         ("outage", re.compile(r"is not connected$|overloaded|temporarily unavailable|service unavailable|bad gateway|gateway time-?out|internal server error|timed[- ]?out|time-?out|(?:^|status |error |code )5\d\d\b|ECONN(?:RESET|REFUSED)|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|fetch failed|network error", re.I))]


def kind_of(type_: str, status: int, text: str) -> str:
    if SCREENING.search(text):  # also when it is reported as a refused content
        return "outage"
    if type_ in ORDINARY or TOO_LONG.search(text) or text.startswith("no connection"):  # the last: OpenCode itself, not the model
        return ""
    if type_ in TYPES:
        return TYPES[type_]
    if type_ == "provider.content-filter":
        return ""
    if status in (402, 429):
        return "limit"
    if status == 401:
        return "sign-in"
    if status == 408 or status >= 500:
        return "outage"
    if "invalid" in type_ or 400 <= status < 500:  # its text repeats what was sent
        return "limit" if BILLING.search(text) else ""
    return next((kind for kind, rx in WORDS if rx.search(text)), "")


def trouble(error, now: float) -> Trouble | None:
    """None for an ordinary error. `error` is what OpenCode reports ({type, message, status, response, retryAfterMs}) or only its text."""
    e = error if isinstance(error, dict) else {"message": str(error or "")}
    text, status, wait = str(e.get("message") or ""), e.get("status"), e.get("retryAfterMs")
    kind = kind_of(str(e.get("type") or ""), status if isinstance(status, int) else 0, text)
    if not kind:
        return None
    if isinstance(wait, (int, float)) and 0 < wait < FAR_S * 1000:
        return Trouble(kind, now + wait / 1000)
    body = e.get("response").get("body") if isinstance(e.get("response"), dict) else ""
    return Trouble(kind, reset_time(text, now) or reset_time(str(body or "")[:20000], now))


def hopeless(pause: dict, now: float) -> bool:
    """The engine tries again by itself. A long pause is worse than another model."""
    return bool(trouble(pause.get("error"), now)) and (float(pause.get("at") or 0) / 1000 - now > RETRY_S or int(pause.get("attempt") or 0) > 2)


# --- when it is over ------------------------------------------------------------------------
UNIT = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
AMOUNT = r"(\d+(?:\.\d+)?)\s*(ms|days?|hours?|hrs?|minutes?|mins?|seconds?|secs?|[dhms])(?![a-z])"
IN = re.compile(rf"(?:(?:again|retry|resets?|available|back) (?:in|after)|retryDelay\"?\s*:)\s*\"?((?:{AMOUNT}[\s,]*(?:and )?)+)", re.I)
SECONDS = re.compile(r"(?:resets?_in_seconds|retry[-_ ]after)\"?\s*[:=]?\s*\"?(\d+(?:\.\d+)?)(?![\d.]*\s*(?:ms|m|h|d))", re.I)
STAMP = re.compile(r"(?:\||reset(?:s?_?at|)\"?\s*[:=]\s*\"?)(\d{13}|\d{10})\b", re.I)
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
CLOCK = re.compile(rf"resets?(?: at| on)? (?:({'|'.join(MONTHS)})[a-z]* (\d{{1,2}}),?(?: at)? )?(\d{{1,2}})(?::(\d\d))?\s?(am|pm)?\b(?: \(?(UTC|GMT)\b)?", re.I)


def _moment(text: str, now: float) -> float:
    """Local time where no zone is named: Claude Code writes the time of this PC."""
    if m := SECONDS.search(text):
        return now + float(m[1])
    if m := IN.search(text):
        return now + sum(float(n) * UNIT["ms" if u.lower() == "ms" else u[0].lower()] for n, u in re.findall(AMOUNT, m[1], re.I))
    if m := STAMP.search(text):
        return int(m[1]) / (1000 if len(m[1]) == 13 else 1)
    if (m := CLOCK.search(text)) and (m[4] or m[5]):
        here = datetime.fromtimestamp(now, timezone.utc if m[6] else None)
        end = here.replace(hour=int(m[3]) % 12 + 12 * (m[5].lower() == "pm") if m[5] else int(m[3]), minute=int(m[4] or 0), second=0, microsecond=0)
        if m[1]:
            end = end.replace(month=MONTHS.index(m[1].lower()[:3]) + 1, day=int(m[2]))
            return (end if end > here else end.replace(year=end.year + 1)).timestamp()
        if timedelta() <= here - end < timedelta(minutes=5):  # it is just over
            return now + LEAST_S
        return (end if end > here else end + timedelta(days=1)).timestamp()
    return 0


def reset_time(text: str, now: float) -> float:
    """0 when the text does not say it, or says something that cannot be right."""
    try:
        end = _moment(text, now)
    except (ValueError, OverflowError, OSError):
        return 0
    return end if now < end < now + FAR_S else 0


# --- who rests until when ----------------------------------------------------------------------
class Resting:
    """Kept in a file, so that a new start does not begin with a model that cannot answer."""

    def __init__(self, file: Path):
        self.file, self.lock = file, threading.Lock()
        try:
            rows = json.loads(file.read_text("utf8"))
            self.rows = {m: r for m, r in rows.items() if isinstance(r, dict) and {"until", "kind", "tries", "sure"} <= r.keys() and isinstance(r["until"], (int, float)) and r["until"] < time.time() + FAR_S and isinstance(r["tries"], int)}
        except (OSError, ValueError, AttributeError):
            self.rows = {}

    def _save(self) -> None:
        self.file.write_text(json.dumps(self.rows, indent=1), "utf8")

    def mark(self, model: str, t: Trouble, now: float) -> float:
        with self.lock:
            old = self.rows.get(model, {})
            if not t.until and old.get("sure") and old["until"] > now:  # the second report of the same limit, without the time
                return old["until"]
            tries = old.get("tries", 0)
            end = max(t.until, now + LEAST_S) if t.until else now + WAITS[min(tries, len(WAITS) - 1)]
            self.rows[model] = {"until": end, "kind": t.kind, "tries": tries + 1, "sure": bool(t.until)}
            self._save()
            return end

    def clear(self, model: str = "", of: str = "") -> None:
        """It works again, or the owner wants to try it. `of`: all models that are connected this way."""
        with self.lock:
            gone = [m for m in self.rows if m == model or of and m.split("/")[0] == of]
            for m in gone:
                del self.rows[m]
            if gone:
                self._save()

    def until(self, model: str, now: float) -> float:
        end = self.rows.get(model, {}).get("until", 0)
        return end if end > now else 0

    def why(self, model: str) -> str:
        return self.rows.get(model, {}).get("kind", "")

    def sure(self, model: str) -> bool:
        """The maker named the time. Otherwise it is only a guess."""
        return bool(self.rows.get(model, {}).get("sure"))


def best(models: list[str], usable: Callable[[str], bool], rest: Resting, now: float) -> str:
    """The first one that is ready. When a model before it rests, others of the same maker come last: they probably have the same trouble."""
    def tired(m: str) -> bool:
        return any(rest.until(x, now) and maker(x) == maker(m) for x in models[:models.index(m)])
    return min((m for m in models if not rest.until(m, now) and usable(m)), key=tired, default="")


def soonest(models: list[str], usable: Callable[[str], bool], rest: Resting, now: float) -> tuple[str, float]:
    return min(((m, end) for m in models if (end := rest.until(m, now)) and usable(m)), key=lambda x: x[1], default=("", 0))


# --- what the owner hears ------------------------------------------------------------------------
STATE = {"limit": "is at its limit", "outage": "does not answer", "sign-in": "needs a new sign-in", "offline": "has no internet"}
OFFLINE = "There is no internet connection."


def clock(end: float, now: float) -> str:
    t = datetime.fromtimestamp(end)
    return f"{t:%H:%M}" if end - now < 86400 else f"{t.day} {t:%B %H:%M}"


def changed(old: str, t: Trouble, new: str) -> str:
    return f"{old} {STATE[t.kind]}, {new} goes on."


def nothing_left(first: str, end: float, now: float, sure: bool = True) -> str:
    when = f"{'at' if end - now < 86400 else 'on'} {clock(end, now)}"
    return "No model on your list is ready." + ((f" {first} is back {when}." if sure else f" I try {first} again {when}.") if first else "")
