"""May a model open this address without asking? An address can carry something out, or reach a device at home."""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import unquote, urlsplit

from agent.risk import KNOWN_SITES, Level, Verdict, classify_url

# Large sites whose owners gain nothing from what stands in an address. A hidden instruction cannot read their logs.
KNOWN = re.compile(r"(?:[\w-]+\.)*(?:python\.org|mozilla\.org|github\.com|stackoverflow\.com|stackexchange\.com|microsoft\.com|wikipedia\.org|wikimedia\.org|arxiv\.org|bbc\.(?:com|co\.uk)|reuters\.com|tagesschau\.de|"
                   r"dwd\.de|wetter\.com|bahn\.de|openstreetmap\.org|nodejs\.org|npmjs\.com|pypi\.org|w3\.org|apache\.org|debian\.org|ubuntu\.com|nasa\.gov|europa\.eu)", re.I)
SEARCH = re.compile(r"(?:(?:www|maps|news|images|m|[a-z]{2})\.)?[\w-]+\.[a-z]+", re.I)  # not script.google.com or docs.google.com: there everybody can collect answers
ASK = Verdict(Level.RISKY, ["opens an address that no search or page has shown, it could carry something out"])


def addresses(text: str) -> set[str]:
    return {clean(u) for u in re.findall(r"https?://[^\s\"'<>()\[\]\\|]+", text)}


def clean(url: str) -> str:
    return url.split("#")[0].rstrip(".,;:!?*_/")


def at_home(host: str) -> bool:
    """This PC, the home network, or an address in numbers, however it is written."""
    if re.fullmatch(r"[\d.]+|0x[\da-fx.]+|.*:.*", host, re.I):
        try:
            return not ipaddress.ip_address(host).is_global
        except ValueError:
            return True
    return "." not in host.strip(".") or bool(re.search(r"\.(?:local|localhost|lan|home|internal|intranet|box|arpa|test|nip\.io|sslip\.io|localtest\.me)\.?$", host, re.I))


def judge_address(url: str, links: set[str] = frozenset()) -> Verdict:
    u = url.strip()
    if not re.match(r"[a-z][a-z0-9+.-]*:", u, re.I) or re.match(r"[\w.-]+:\d", u):
        u = "https://" + u
    v = classify_url(u)
    if v.level >= Level.CRITICAL:
        return v
    try:
        parts = urlsplit(u)
        host = (parts.hostname or "").rstrip(".")
        port = parts.port
    except ValueError:
        return Verdict(Level.CRITICAL, ["opens an address that cannot be read"])
    if not host or parts.username is not None or "\\" in u or re.search(r"[\x00-\x20]", u) or not host.isascii():
        return Verdict(Level.CRITICAL, ["opens an address that is written in a misleading way"])
    if at_home(host) or port not in (None, 80, 443):
        return Verdict(Level.RISKY, ["opens a device in your network or a service on this PC"])
    if v.level > Level.SAFE:
        return v
    if clean(u) in links:
        return v
    rest = unquote(unquote(u.split("://", 1)[1]))
    onward = "//" in rest or re.search(r"/(?:url|redirect|amp|l|link|aclk)\b|[?&](?:url|u|q|to|next|target|redirect\w*)=\w+[.:]\w", rest, re.I)
    if (KNOWN.fullmatch(host) or KNOWN_SITES.match(u) and SEARCH.fullmatch(host)) and not onward:
        return v
    if not parts.query and parts.path in ("", "/") and len(host) <= 30 and host.removeprefix("www.").count(".") == 1 and not re.search(r"\d{4}", host):
        return v  # only the front page. A longer host name could carry something: words.evil.example
    return ASK
