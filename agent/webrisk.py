"""What is free on a web page, and what needs the owner. Pure functions.

Free is only what is harmless by its structure: going to an address with GET, and filling a field. A click runs a script of the page, and nobody can know what that does, so it asks.
Names never make a step free, because they can lie and come in every language. They only make a question stricter: two answers instead of one.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from agent.risk import BUY, DELETE, OUT, PAY, VAULT_NAME, Element, Facts, Level, Verdict, _rx, classify_activation
from places import elsewhere, odd, own, secret
from web import clean, judge_address

SAFE = Verdict(Level.SAFE)
VAULT_HOST = re.compile(r"(?:^|\.)(?:passwords\.google\.com|pass\.proton\.me|[\w-]*(?:1password|bitwarden|vaultwarden|dashlane|lastpass|nordpass|enpass|roboform|keepersecurity)[\w-]*\.\w+)$", re.I)
VAULT_TITLE = re.compile(rf"^\W*{VAULT_NAME.pattern}(?:\s+web)?\s*(?:vault|$)", re.I)
NO_COOKIES = re.compile(r"(?:reject|decline) (?:all(?: cookies)?|cookies)|(?:(?:use|accept|allow) )?only (?:strictly )?(?:necessary|essential)(?: cookies)?|(?:necessary|essential) cookies only|"
                        r"(?:alle(?: cookies)?|cookies) ablehnen|nur (?:notwendige|erforderliche|essenzielle)(?: cookies)?(?: (?:akzeptieren|zulassen|erlauben))?", re.I)
# In the name or anywhere in the address of a link
ACTION = re.compile(r"(?<!\w)(?:pay(?:now|ments?)?(?! pal)|buy(?:now)?|purchas\w*|delet\w*|remov\w*|(?:log|sign|opt) ?(?:out|off)|unsub\w*|confirm\w*|accept\w*|grant|cancel\w*|supprim\w*|(?:re)?order now|(?:place|complete|submit)(?: (?:my|your|the|this))? order|transfer|checkout|subscribe|abonnieren|erase|(?:ü|ue)berweis\w*|send (?:the )?money|donate(?: now)?|spenden|(?:kosten|zahlungs)pflichtig|kaufen|bestellen|bezahl\w*|l(?:ö|oe)sch\w*|entfernen|k(?:ü|ue)ndig\w*|"
                    r"abmeld\w*|abbestell\w*|best(?:ä|ae)tig\w*|akzeptier\w*|annehmen|zustimm\w*|genehmig\w*|gew(?:ä|ae)hren|aufl(?:ö|oe)s\w*)(?!\w)", re.I)
# Only in a short part of an address: in a headline they are ordinary words
ACTS = set("add activate approve authorize charge checkout close create deactivate destroy disable donate drop edit enable execute invite join order post publish reset revoke run save send set submit subscribe transfer update upgrade vote senden ueberweisen".split())
SEARCHES = {"q", "s", "k", "query", "search", "search_query", "keyword", "keywords", "suche"}  # what somebody looks for does nothing
WHAT = {"action", "act", "do", "op", "cmd", "command", "method", "mode", "event", "task"}  # their value says what the address does
TWICE = (PAY, BUY, DELETE, OUT, _rx("grant", "authori[sz]e", "allow", "zulassen", "erlauben", "order", "(?:kosten|zahlungs)pflichtig", "bestellen", "spenden", "donate"))
FILLER = re.compile(r"^(?: ?(?:yes|ja|ok|okay|continue|weiter|and|und|click|klicken|here|hier|to|now|jetzt|please|bitte)(?= ))+ ?", re.I)  # words before the action of a link
MONEY = re.compile(r"(?:[€$£\uff04]|EUR|USD|GBP|CHF)\s?\d[\d.,]*|\d[\d.,]*\s?(?:[€$£\uff04]|EUR|USD|GBP|CHF)", re.I)
PRIVATE = re.compile(r"[\w.+-]+@[\w-]+\.\w|\b[a-z]:[\\/]\w|\b[A-Z]{2}\d{2}(?: ?\w{4}){3,}|\b(?:sk|ghp|gho|ghs|github_pat|glpat|nvapi|xox[abp]|AKIA|AIza)[-_\w]{8,}|-----BEGIN|\beyJ[\w-]{10,}\.", re.I)
KNOWN_FILE = re.compile(r"\.(?:pdf|docx|xlsx|pptx|od[tsp]|txt|md|csv|ics|png|jpe?g|gif|webp|mp3|wav|m4a|mp4|mov)$", re.I)
CLIPBOARD = {("ctrl", "c"), ("ctrl", "v"), ("ctrl", "x"), ("ctrl", "shift", "v"), ("shift", "insert"), ("ctrl", "insert"), ("shift", "delete")}
MOVES = {("tab",), ("shift", "tab"), ("escape",), ("pageup",), ("pagedown",), ("home",), ("end",)}
EDITS = {("up",), ("down",), ("left",), ("right",), ("backspace",), ("delete",), ("ctrl", "a"), ("space",)}


def worst(*all_: Verdict) -> Verdict:
    return max(all_, key=lambda v: v.level)


def ask(why: str, level: Level = Level.RISKY) -> Verdict:
    return Verdict(level, [why])


def recognised(*texts: str) -> Level:
    return Level.CRITICAL if any(x.search(t) for t in texts for x in (*TWICE, MONEY)) else Level.RISKY


# --- addresses -------------------------------------------------------------------------
def spaced(text: str) -> str:
    """deleteItem, log-out, sign_out: as single words"""
    return re.sub(r"(?<=[a-z])(?=[A-Z])|[\W\d_]+", " ", text)


def acts(url: str) -> bool:
    """The address names an action."""
    u = urlsplit(url)
    path, pairs = unquote(u.path), parse_qsl(u.query, keep_blank_values=True)
    everything = " / ".join([path, unquote(u.fragment), *(k for k, _ in pairs), *(v for k, v in pairs if k.lower() not in SEARCHES)])
    parts = [spaced(p).lower().split() for p in [*path.split("/"), *(k for k, _ in pairs), *(v for k, v in pairs if k.lower() in WHAT)]]
    return bool(ACTION.search(spaced(everything))) or any(len(p) <= 3 and ACTS & set(p) for p in parts)


def leads_to(url: str) -> Verdict:
    """An address that the page itself holds, opened with GET and without a script."""
    try:
        u = urlsplit(url)
        front = f"{u.scheme}://{u.netloc}/"
    except ValueError:
        return ask("opens an address that cannot be read", Level.CRITICAL)
    if u.scheme not in ("http", "https"):
        return ask(f"address type {u.scheme}: starts another program or opens files of this PC", Level.HANDOFF)
    v = judge_address(front, {clean(front)})
    if acts(url):
        v = worst(v, ask("the address itself does something, for example ordering or deleting"))
    # long numbers are normal in addresses. What a page could put into one, it could also send by itself
    return worst(v, ask("the address holds something private")) if PRIVATE.search(unquote(u.path + "?" + u.query)) else v


def written(url: str, links: set[str] = frozenset()) -> Verdict:
    """An address from the model."""
    return leads_to(url) if clean(url) in links else worst(leads_to(url), judge_address(url, links))


def place(url: str, title: str = "") -> Verdict:
    """The page where Jarvis is. Checked before every look and every step, because redirects and scripts can lead anywhere."""
    if url in ("", "about:blank"):
        return SAFE
    if not re.match(r"https?:", url, re.I):
        return ask("this is no web page, TinTin does not work there", Level.HANDOFF)
    try:
        u = urlsplit(url)
        host, front = u.hostname or "", f"{u.scheme}://{u.netloc.rsplit('@', 1)[-1]}/"
    except ValueError:
        return ask("opens an address that cannot be read", Level.CRITICAL)
    if VAULT_HOST.search(host) or VAULT_TITLE.search(title):
        return ask("a password manager, only the owner works there", Level.HANDOFF)
    return judge_address(front, {clean(front)})


# --- steps ----------------------------------------------------------------------------------
def ordinary(text: str) -> bool:
    """Plain words as in a normal search, with up to two short numbers that do not stand together. A password, a key, a phone or card number is none."""
    words = re.findall(r"[^\s.,;:!?'\"()&+-]+", text)
    numbers = [i for i, w in enumerate(words) if w.isdecimal() and len(w) <= 4]
    return len(text) <= 150 and all(i in numbers or w.isalpha() and len(w) <= 20 and (w.isupper() or sum(c.isupper() for c in w) <= 2) for i, w in enumerate(words)) and (
        not numbers or len(numbers) <= 2 and numbers[-1] - numbers[0] != 1 and len(words) > len(numbers))


def does(names: list[str]) -> bool:
    """The name of a link says that it does something."""
    return any(ACTION.search(spaced(n)) for n in names)


def route(f: dict) -> tuple[str, Verdict]:
    """The address that a link or a search leads to. It is opened instead of clicking, so no script of the page runs. Empty: only a click does it."""
    if s := f["search"]:
        return s["address"], worst(SAFE if ordinary(s["text"]) else ask(f"sends {s['text'][:150]!r} to {urlsplit(s['address']).netloc}"), leads_to(s["address"]))
    if f["href"] and clean(f["href"]) != clean(f["url"]):  # a link to its own page is a button
        # twice only when it begins with the action, also after words like "Continue and": "Pay now", not "Hotel Adler, free cancellation, 120 EUR"
        level = max((recognised(n) for n in f["names"] if ACTION.match(FILLER.sub("", spaced(n)).strip()) or re.search("pflichtig", n, re.I)), default=Level.RISKY)
        return f["href"], worst(ask(f"the link is called {' | '.join(f['names'])[:120]!r}", level) if does(f["names"]) else SAFE, leads_to(f["href"]))
    return "", SAFE


def about(f: dict) -> str:
    """What the owner has to know: the page, and where a form goes with what."""
    u, form = urlsplit(f["url"]), f["form"]
    to, said = urlsplit(form["action"]) if form else None, "; ".join(f"{x['name'] or 'field'}: {x['value'][:100] or 'filled in'}" for x in f["fields"] if not x["hidden"] and (x["value"] or x["filled"]))
    return f"on {u.netloc}{u.path[:60]}" + (f", form to {to.netloc}{to.path[:60]}" if form else "") + (f" ({said[:200]})" if said else "")


def press(target: list[dict]) -> Verdict:
    """A real click, or Enter or Space. `target`: the thing, a button that lies on it, and what it lies in."""
    f = target[0]
    if len(target) == 1 and f["kind"] == "button" and f["banner"] and "cookie" in f["text"].lower() and f["names"] and all(NO_COOKIES.fullmatch(n) for n in f["names"]):
        return SAFE
    names = [n for x in target for n in x["names"]]
    pays = " checkout" if any(x["cards"] for x in target) or re.search(r"/(?:checkout|payment|pay|kasse)\b", f["url"]) else ""
    known = classify_activation(Element(" | ".join(names), "button"), Facts(process="web", title=f["title"] + pays, text=f["text"], dialog=f["dialog"]))
    # with every name it has at this moment: what a screen reader is told can differ from what stands there
    return Verdict(max(recognised(*names), Level.CRITICAL if known.level == Level.CRITICAL else Level.RISKY), [f"{' | '.join(names)[:120]!r} {about(f)}", *(known.reasons if known.level == Level.CRITICAL else [])])


def fill(f: dict, text: str) -> Verdict:
    if f["kind"] == "file":
        return upload(text)
    if f["kind"] == "choice":  # the page can start something as soon as it is chosen
        return ask(about(f), recognised(text))
    if f["kind"] != "field":
        return ask("this is no field, use click", Level.HANDOFF)
    if f["secret"] or card(text):
        return ask("a password, code or card number is needed", Level.HANDOFF)
    if any(re.search(r"\bterminal\b|\bconsole\b|\bkonsole\b", n, re.I) for n in f["names"]):
        return ask("types into a terminal", Level.CRITICAL)
    # a page can read a field while it is being filled
    return ask(f"{about(f)}: the page can read this text at once, and it looks private") if PRIVATE.search(text) or re.search(r"\d{6,}", text) or any(len(w) > 11 and not ordinary(w) for w in text.split()) else SAFE


def card(text: str) -> bool:
    """A card number, by its check digit."""
    for m in re.findall(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)", text):
        d = [int(x) for x in m if x.isdigit()][::-1]
        if not (sum(d[::2]) + sum(sum(divmod(2 * x, 10)) for x in d[1::2])) % 10:
            return True
    return False


def upload(name: str) -> Verdict:
    path = Path(name)
    if elsewhere(name) or odd(name) or not path.is_absolute() or not path.is_file():
        return ask("the file must be named with its whole path on this PC", Level.HANDOFF)
    if own(path):
        return ask("TinTin's own files are closed for models", Level.BLOCKED)
    plain = KNOWN_FILE.search(path.name) and not secret(str(path.resolve()))
    return ask(f"gives the file {path.name} to this page", Level.RISKY if plain else Level.CRITICAL)


def keys(combo: tuple[str, ...], f: dict | None, url: str) -> Verdict:
    """`f`: what has the focus. Only moving around and editing a field are free, all other keys can start something."""
    if combo in CLIPBOARD:
        return ask("the clipboard belongs to the owner, use fill", Level.HANDOFF)
    if f and f["secret"] and len(combo[-1]) == 1:
        return ask("a password, code or card number is needed", Level.HANDOFF)
    if combo in MOVES or combo in EDITS and f and f["kind"] == "field":
        return SAFE
    if not f:
        return ask(f"on {urlsplit(url).netloc}, nothing has the focus")
    v = press([{**f, "names": [*f["names"], *(f["form"] or {}).get("button", [])]}])
    return Verdict(v.level, [*v.reasons, f"text: {f['value'][:150]!r}"]) if f["value"] and not f["form"] else v


def essence(target: list[dict]) -> list:
    """What a yes stands for: the thing, its form with all fields, and the text around it. As soon as one of these is different, the owner is asked again."""
    return [{**f, "url": f["url"].split("#")[0], "title": ""} for f in target]
