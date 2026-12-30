"""Risk rules. Pure functions: facts in, level out. No model, no I/O.

SAFE      runs freely: undoable or read-only everyday work.
RISKY     one yes: leaves this PC or changes something, but small or recoverable.
CRITICAL  double confirmation: money, data loss, unknown programs, secrets, security, commands with side effects.
HANDOFF   the owner does this one step (password, card data, Windows security prompt), then the agent goes on.
BLOCKED   only the agent's own rules, token and log. Nothing else is blocked.

"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from enum import IntEnum
from pathlib import PurePath


class Level(IntEnum):
    SAFE = 0
    RISKY = 1
    CRITICAL = 2
    HANDOFF = 3
    BLOCKED = 4


@dataclass
class Element:
    name: str = ""
    role: str = ""
    protected: bool = False
    editable: bool = False
    text: str = ""
    kind: str = ""               # what Explorer says the item is, for example "File folder"
    id: str = ""                 # Windows' own id, tells two buttons with the same name apart


@dataclass
class Facts:
    process: str = ""            # exe name, lower case
    title: str = ""
    text: str = ""               # visible names and texts of the window (untrusted)
    element: Element | None = None   # what the action really hits, resolved at execution time
    focused: Element | None = None
    editor_text: str = ""        # text a SQL editor would run
    dialog: bool = False
    only_button: bool = False    # a notice whose single button just closes it


@dataclass
class Verdict:
    level: Level
    reasons: list[str] = field(default_factory=list)


def _rx(*words: str) -> re.Pattern:
    return re.compile(r"(?<!\w)(?:" + "|".join(words) + r")(?!\w)", re.I)


# English and German labels: this PC shows both.
PAY = _rx(r"pay(?: now)?", "buy now", "place (?:your )?order", "order now", "donate", "submit order", "send money", "geld senden", "bestellung absenden",
          "jetzt (?:kaufen|bezahlen|bestellen)", "bezahlen", "zahlungspflichtig bestellen", "bestellung aufgeben",
          r"confirm (?:payment|order|purchase)", r"complete (?:payment|order|purchase)", "start (?:free )?trial")
BUY = _rx("transfer", "überweisen", "überweisung", "buy", "purchase", "kaufen", "subscribe", "abonnieren", "checkout", "zur kasse", "upgrade", "rent", "book", "buchen", "bid")
CARD = _rx("card number", "cvv", "cvc", "kartennummer", "order total", "gesamtsumme", "zahlungsart")
CHECKOUT = _rx("checkout", "payment", "zahlung", "kasse", "iban")
DELETE = _rx("delete", "remove", "erase", "discard", "empty", "löschen", "entfernen", "verwerfen", "leeren", "uninstall", "deinstallieren", "drop", "truncate", "wipe", "reset", "clear all", "alle löschen", "destroy", "terminate", "force push")
HARD_DELETE = _rx("delete", "erase", "wipe", "drop", "truncate", "uninstall", "löschen", "deinstallieren", "discard", "verwerfen")
PERMANENT = _rx("empty (?:recycle bin|trash)", "papierkorb leeren", "destroy", "terminate", "force push", "factory reset", "permanently", "permanent", "endgültig", "for ever", "forever", "cannot be undone", "can't be undone", "nicht rückgängig")
DATABASE = _rx("database", "databases", "datenbank", "schema", "postgres(?:ql)?", "sqlite", "mysql", "mongodb", "table", "tabelle", "volumes?")
SEND = _rx("send", "submit", "post", "publish", "share", "reply", "apply(?: now)?", "easy apply", "upload", "senden", "absenden", "veröffentlichen",
           "teilen", "antworten", "bewerben", "bewerbung absenden", "hochladen", "accept", "agree", "zustimmen", "akzeptieren", "save", "speichern",
           "overwrite", "replace", "überschreiben", "ersetzen", "log ?out", "sign out", "abmelden")
OUT = re.compile(r"\b(?:send|publish|submit|post|share)\b|senden|veröffentlichen|teilen", re.I)
OPEN_DOWNLOAD = re.compile(r"^\s*(?:open file|datei öffnen|open when done|keep|keep anyway|behalten|trotzdem behalten|always open)", re.I)
ADDRESS_BAR = re.compile(r"address and search bar|search or enter (?:web )?address|search with .{1,30} or enter address|address bar|adress- und suchleiste|"
                         r"adressleiste|mit .{1,30} suchen oder adresse eingeben|suche oder adresse eingeben|adresse und suchleiste", re.I)
RUN_SQL = _rx("run", "execute", "ausführen", "f5", "query")
FOLDER = re.compile(r"^(?:file folder|dateiordner)$", re.I)
PROGRAM = re.compile(r"application|anwendung|script|skript|installer|batch|shortcut|verknüpfung|registry|registrierung", re.I)
SEND_ALL = _rx("send (?:to )?all", "reply all", "allen antworten", "send campaign", "bcc")
INSTALL = _rx("install", "installieren", "run anyway", "trotzdem ausführen")
HARMLESS = re.compile(r"cookie|\bfilters?\b|\bsearch\b|\bsuche\b|\bzoom\b|\bsort|\bview\b|\bhighlight|\bformatting\b|\bselection\b|sign in|log ?in|anmelden|\bdraft\b|\bentwurf\b", re.I)
MOVE_ON = _rx("continue", "weiter", "next", "finish", "fertig(?: stellen)?", "proceed")
DOC_APPS = {"notepad.exe", "winword.exe", "excel.exe", "powerpnt.exe", "mspaint.exe", "notepad++.exe", "soffice.bin", "obsidian.exe", "wordpad.exe"}
DB_TITLE = re.compile(r"pgadmin|phpmyadmin|adminer|supabase|mongodb compass|dbeaver|sql editor|docker desktop", re.I)
GENERIC = _rx("ok", "yes", "ja", "continue", "weiter", "next", "confirm", "bestätigen", "proceed", "finish", "fertig(?: stellen)?", "allow", "zulassen", "don't save", "nicht speichern", "run", "execute", "ausführen")
SECURITY = _rx("real-time protection", "echtzeitschutz", "tamper protection", "turn off (?:windows )?(?:defender|firewall|protection)", "disable (?:defender|firewall|protection|antivirus)")
SECRET_FIELD = _rx("password", "passwort", "kennwort", "passphrase", "pin", "card number", "kartennummer", "cvv", "cvc", "security code", "sicherheitscode",
                   "one-time code", "verification code", "einmalcode", "bestätigungscode", "otp", "2fa code", "iban")

TERMINALS = {"windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe", "openconsole.exe", "bash.exe", "mintty.exe", "wsl.exe",
             "ubuntu.exe", "wezterm-gui.exe", "alacritty.exe", "putty.exe", "python.exe", "claude.exe", "codex.exe", "opencode.exe"}
IDES = {"code.exe", "cursor.exe", "windsurf.exe", "antigravity.exe", "pycharm64.exe", "idea64.exe", "devenv.exe", "kiro.exe"}
# answers to the permission question of a coding tool inside an editor
TOOL_ASKS = _rx(r"(?:always |don't )?allow\b.*", r"approve\b.*", r"(?:yes, i )?trust\b.*", r"yes\b.*", r"proceed\b.*", r"continue\b.*", r"accept\b.*", r"bypass\b.*", r"auto-?accept\b.*")
SQL_TOOLS = {"docker desktop.exe", "pgadmin4.exe", "dbeaver.exe", "datagrip64.exe", "ssms.exe", "heidisql.exe", "db browser for sqlite.exe", "tableplus.exe"}
UAC = {"consent.exe", "credentialuibroker.exe", "logonui.exe", "lockapp.exe"}
STORE = {"winstore.app.exe"}
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe", "chromium.exe", "librewolf.exe", "waterfox.exe", "zen.exe", "iexplore.exe", "duckduckgo.exe"}
VAULT_PROGRAM = re.compile(r"keepass|1password|bitwarden|dashlane|lastpass|proton ?pass|nordpass|enpass|roboform|(?:identities|robotaskbaricon)\.exe$", re.I)  # start of the program name
VAULT_NAME = re.compile(r"\b(?:keepass(?:xc)?|1password|bitwarden|vaultwarden|dashlane|lastpass|proton ?pass|nordpass|enpass|roboform|password manager|passwort-?manager)\b", re.I)
VAULT_WINDOW = re.compile(r"(?:^|\\)(?:credential manager|anmeldeinformationsverwaltung|windows security|windows-sicherheit|stored user names and passwords|gespeicherte benutzernamen und kennwörter)$|\.kdbx?\b", re.I)
DEFENDER = {"applicationframehost.exe", "sechealthui.exe"}  # the settings page "Windows Security" is no password prompt
INSTALLERS = {"msiexec.exe", "setup.exe", "install.exe"}
AI_CHAT = re.compile(r"\bclaude\b|\bchatgpt\b|\bcodex\b|\bgemini\b|\bcopilot\b", re.I)

RUNNABLE = {".exe", ".msi", ".msix", ".appx", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".hta", ".scr", ".com", ".pif",
            ".reg", ".lnk", ".url", ".jar", ".py", ".pyw", ".sh", ".cpl", ".msc", ".iso", ".img", ".chm", ".application", ".msixbundle", ".appxbundle", ".appinstaller", ".msp", ".msu", ".settingcontent-ms",
            ".docm", ".xlsm", ".pptm", ".xlam", ".xll", ".library-ms", ".search-ms", ".gadget", ".inf", ".ps1xml", ".vhd", ".vhdx"}
RUNNABLE_NAME = re.compile(r"\.(?:" + "|".join(e[1:] for e in sorted(RUNNABLE, key=len, reverse=True) if e not in (".com", ".url")) + r")(?![\w-])", re.I)
RUNNABLE_FILE = re.compile(r"[^@/]*" + RUNNABLE_NAME.pattern + r"\s*", re.I)  # the whole label is a file name
DB_FILES = {".db", ".sqlite", ".sqlite3", ".mdb", ".accdb", ".mdf", ".ldf", ".dump", ".bak"}
MONEY = re.compile(r"[€$£]\s?\d|\d\s?(?:€|EUR|USD|GBP|CHF)", re.I)
CODE_FILE = re.compile(r"\.(?:py|tsx?|jsx?|md|html?|css|java|go|rs|cs|cpp|h|vue)$", re.I)
SECRET_PATH = re.compile(r"(?:^|[\\/:])(?:\.claude|\.env[^\\/]*|\.ssh|\.aws|\.gnupg|\.noca|\.claude\.json|\.credentials[^\\/]*|service-auth-token|id_[a-z0-9]+|"
                         r"[^\\/]*(?:credential|secret|password|passwort|api[_-]?key|token)[^\\/]*|login data|cookies|[^\\/]*\.(?:pem|key|pfx|p12|kdbx))(?:$|[\\/])", re.I)
SAFE_HOTKEYS = {("ctrl", "v"), ("ctrl", "x"), ("shift", "tab"), ("alt", "tab"), ("ctrl", "p"), ("ctrl", "u"), ("ctrl", "k"), ("ctrl", "h"), ("alt", "left"), ("alt", "right"), ("ctrl", "shift", "t"), ("win", "e"), ("win", "d"), ("ctrl", "r"), ("ctrl", "+"), ("ctrl", "-"), ("ctrl", "0"), ("ctrl", "c"), ("ctrl", "a"), ("ctrl", "z"), ("ctrl", "y"), ("ctrl", "f"), ("ctrl", "t"), ("ctrl", "l"), ("ctrl", "tab"), ("ctrl", "shift", "tab"),
                ("ctrl", "home"), ("ctrl", "end"), ("ctrl", "b"), ("ctrl", "i"), ("ctrl", "n")}
HARD_HOTKEYS = {("shift", "delete"), ("ctrl", "shift", "delete"), ("ctrl", "delete"), ("alt", "shift", "delete")}
SAFE_KEYS = {"up", "down", "left", "right", "home", "end", "pageup", "pagedown", "tab", "escape", "esc", "backspace"}
READ_SQL = re.compile(r"^\s*(?:select|explain|show)\b", re.I)
WRITE_SQL = re.compile(r"\b(?:drop|delete|truncate|alter|update|insert|create|grant|revoke|copy|call|do|merge|replace|vacuum|into)\b", re.I)
BULK = 10


def is_secret(path: str) -> bool:
    """token_utils.py is source code, service-auth-token is a secret."""
    p = path.strip("'\"")
    if CODE_FILE.search(p):
        p = re.split(r"[\\/]", p)
        p = "/".join(p[:-1]) + "/"
    return bool(SECRET_PATH.search(p))


def vault(process: str, title: str) -> bool:
    """A password manager or a password prompt of Windows. Nothing in it is read, shown or touched: the owner works there."""
    p, t = process.lower(), title.strip()
    if p in UAC or VAULT_PROGRAM.match(p):
        return True
    if p in BROWSERS or p == "applicationframehost.exe":  # the web page or the Store version of one
        if VAULT_NAME.search(t):
            return True
    return p not in DEFENDER and bool(VAULT_WINDOW.search(t))


ALIAS = {"return": "enter", "del": "delete", "control": "ctrl", "strg": "ctrl", "spacebar": "space", " ": "space", "windows": "win", "super": "win", "meta": "win",
         "esc": "escape", "option": "alt", "\n": "enter", "entf": "delete"}
ORDER = {"win": 0, "ctrl": 1, "alt": 2, "shift": 3}


def canon(a: dict) -> tuple[str, ...]:
    """One spelling per key combination. hands.py presses exactly this result, so rules and fingers always agree."""
    raw = a.get("keys") or [a.get("key", "")]
    raw = raw if isinstance(raw, (list, tuple)) else [raw]
    ks = {ALIAS.get(k, k) for k in (str(x).lower() if str(x) == " " else str(x).lower().strip() for x in raw)}
    return tuple(sorted(ks, key=lambda k: (ORDER.get(k, 9), k)))


def classify_sql(text: str) -> Verdict:
    plain = Verdict(Level.CRITICAL, ["runs SQL that changes data, or SQL that cannot be read"])
    if re.search(r"[\\$#]|/\*!", text):  # quoting tricks: do not even try
        return plain
    # one pass from left to right, so a comment mark inside a string stays a string
    body = re.sub(r"'(?:[^']|'')*'|\"[^\"]*\"|--[^\n]*|/\*.*?\*/", lambda m: " s " if m[0][0] in "'\"" else " ", text, flags=re.S)
    parts = [p for p in body.split(";") if p.strip()]
    if not parts or re.search(r"['\"]|--|/\*", body) or not all(READ_SQL.match(p) and not WRITE_SQL.search(p) for p in parts):
        return plain
    if any(fn.lower() not in SQL_FUNCTIONS for fn in re.findall(r"(\w+)\s*\(", body)):
        return Verdict(Level.RISKY, ["query calls a function that may change something"])
    return Verdict(Level.SAFE)


SQL_FUNCTIONS = {"count", "sum", "min", "max", "avg", "coalesce", "now", "lower", "upper", "date_trunc", "length", "round", "in", "exists", "and", "or", "not", "on", "where",
                 "from", "select", "cast", "extract", "substring", "over", "row_number", "distinct", "as", "any", "values", "date", "concat", "trim", "abs", "nullif"}


KNOWN_SITES = re.compile(r"(?:https?://)?(?:[\w-]+\.)*(?:google\.(?:com|de)|bing\.com|duckduckgo\.com|ecosia\.org|startpage\.com|wikipedia\.org|youtube\.com|openstreetmap\.org)(?:[/?#]|$)", re.I)


def _plain_words(u: str) -> bool:
    """A search or page name of ordinary words on a known site. No other address inside, no long or random looking piece."""
    from urllib.parse import unquote_plus
    text = unquote_plus(u.split("://", 1)[-1])
    pieces = re.split(r"[\W_]+", text)
    return bool(KNOWN_SITES.match(u)) and "//" not in text and not re.search(r"/(?:url|redirect|amp|l|link|aclk)\b", text) and len(text) <= 180 and not any(
        len(p) >= 25 or len(p) >= 12 and len(re.findall(r"\d", p)) >= 3 for p in pieces)


def classify_url(url: str) -> Verdict:
    u = url.strip()
    scheme = re.match(r"([a-z][a-z0-9+.-]*):(?=\S)(?!\d)", u, re.I)  # "note: buy milk" is a search
    if scheme and scheme.group(1).lower() not in ("http", "https"):
        return Verdict(Level.CRITICAL, [f"address type {scheme.group(1)}: can run code or open local files"])
    if len(u) > 300 or not _plain_words(u) and re.search(r"[?&#][^=]*=[^&]{40,}|[\w-]{32,}", u) or re.search(r"\b(?:sk|ghp|gho|xox[abp]|AKIA)[-_\w]{8,}|[\w.]+(?:@|%40)[\w-]+\.\w", u):
        return Verdict(Level.RISKY, ["the address could carry data from the screen"])
    if re.search(r"\.(?:exe|msi|msix|bat|cmd|ps1|zip|iso)(?:$|[?#])", u, re.I):
        return Verdict(Level.RISKY, ["downloads a program or archive"])
    return Verdict(Level.SAFE)


def is_checkout(f: Facts) -> bool:
    # one loose word in a mail is not a payment page: the title, or a card or total field, or two different signals
    return bool(CHECKOUT.search(f.title) or CARD.search(f.title) or CARD.search(f.text) or len({m.lower() for m in CHECKOUT.findall(f.text)}) >= 2)


def is_db(f: Facts) -> bool:
    return f.process in SQL_TOOLS or bool(DB_TITLE.search(f.title))


def _sensitive(f: Facts) -> str:
    if is_db(f):
        return "database window"
    if f.process in INSTALLERS:
        return "installer window"
    return "payment page" if is_checkout(f) else ""


def _typing_target(f: Facts) -> Verdict | None:
    if f.process in TERMINALS or f.process in IDES:
        return Verdict(Level.CRITICAL, ["types into a terminal or code editor"])
    if f.process == "explorer.exe" and f.title.strip().lower() in ("run", "ausführen"):
        return Verdict(Level.CRITICAL, ["types into the Run box"])
    if AI_CHAT.search(f.title):
        return Verdict(Level.CRITICAL, ["gives orders to another AI agent"])
    return None


def _secret_field(el: Element | None) -> bool:
    return bool(el and (el.protected or (el.editable and SECRET_FIELD.search(el.name))))


def classify_activation(el: Element | None, f: Facts) -> Verdict:
    """A click, Enter or Space that activates `el`. A name of several parts is as risky as its worst part, so "View" cannot cover up "Apply now"."""
    parts = [p.strip() for p in re.split(r"\s\|\s|[\r\n]+", el.name) if p.strip()] if el else []
    if el and len(parts) > 1:
        return max((_activation(replace(el, name=p), f) for p in parts), key=lambda v: v.level)
    return _activation(el, f)


def _activation(el: Element | None, f: Facts) -> Verdict:
    where = _sensitive(f)
    if el is None or not re.search(r"\w", el.name) and el.name.strip() not in tuple("+-−×÷*/=.,%()"):  # a symbol or an icon says nothing
        return Verdict(Level.CRITICAL if where else Level.RISKY, [f"target has no readable name{' in a ' + where if where else ''}"])
    n = el.name
    if SECURITY.search(n):
        return Verdict(Level.CRITICAL, ["switches off protection"])
    if PAY.search(n) and el.role not in ("tab", "document", "edit"):
        return Verdict(Level.CRITICAL, ["payment, order or subscription"])
    if BUY.search(n) and el.role not in ("tab", "document", "edit"):
        paid = where == "payment page" or MONEY.search(f.text)
        return Verdict(Level.CRITICAL if paid and el.role != "link" else Level.RISKY, ["starts a purchase or subscription"])
    if OPEN_DOWNLOAD.search(n) or RUNNABLE_FILE.fullmatch(n) and not re.fullmatch(r"\s*\w+\.js\s*", n, re.I) or RUNNABLE_NAME.search(n) and (f.process == "explorer.exe" or re.search(r"\d\s?[KMG]i?B\b", n)):
        if el.role == "link" and not OPEN_DOWNLOAD.search(n):
            return Verdict(Level.RISKY, ["may download a program"])
        if el.role not in ("tab", "document", "edit", "text"):
            return Verdict(Level.CRITICAL, ["opens a downloaded file or a program"])
    if f.process == "explorer.exe" and FOLDER.search(el.kind):
        return Verdict(Level.SAFE)
    if f.process == "explorer.exe" and el.role in ("list_item", "data_item") and (not PurePath(n).suffix or PROGRAM.search(el.kind)):
        return Verdict(Level.CRITICAL, ["opens an item in Explorer whose type is hidden"])
    if f.process == "explorer.exe" and re.match(r"\s*format", n, re.I):
        return Verdict(Level.CRITICAL, ["formats a drive"])
    if HARMLESS.search(n) and not where and not PERMANENT.search(n) and not DATABASE.search(n) and not HARD_DELETE.search(n) and not OUT.search(n):
        return Verdict(Level.SAFE)
    if DELETE.search(n):
        if DATABASE.search(n) or is_db(f) or (f.dialog and DATABASE.search(f.text)):
            return Verdict(Level.CRITICAL, ["deletes database content"])
        if PERMANENT.search(n) or (f.dialog and PERMANENT.search(f.text)):
            return Verdict(Level.CRITICAL, ["deletes permanently"])
        return Verdict(Level.RISKY, ["deletes or discards something"])
    if SEND_ALL.search(n):
        return Verdict(Level.CRITICAL, ["sends to many recipients"])
    if f.process in INSTALLERS or re.search(r"run anyway|trotzdem ausführen", n, re.I):
        return Verdict(Level.CRITICAL, ["installs from an unknown source"])
    if INSTALL.search(n) and el.role != "link" or n.strip().lower() in ("get", "abrufen") and f.process in STORE:
        ok = f.process in STORE
        return Verdict(Level.RISKY if ok else Level.CRITICAL, ["installs from the Microsoft Store" if ok else "installs from outside the Microsoft Store"])
    if GENERIC.search(n) and el.role not in ("tab", "document"):
        if where:
            return Verdict(Level.CRITICAL, [f"confirms a step in a {where}"])
        if f.dialog and (PERMANENT.search(f.text) or (DELETE.search(f.text) and DATABASE.search(f.text))):
            return Verdict(Level.CRITICAL, ["confirms a permanent deletion"])
        if f.only_button and re.fullmatch(r"\s*(?:ok|okay|close|schließen)\s*", n, re.I):
            return Verdict(Level.SAFE)
        if MOVE_ON.search(n) and not f.dialog:
            return Verdict(Level.SAFE)
        return Verdict(Level.RISKY, ["confirms or continues something"])
    if re.search(r"^(?:save|speichern)\b", n, re.I) and f.process in DOC_APPS and not f.dialog:
        return Verdict(Level.SAFE)
    if SEND.search(n):
        return Verdict(Level.RISKY, ["sends, saves or changes something"])
    if el.role == "button" and where:
        return Verdict(Level.RISKY, [f"button in a {where}"])
    return Verdict(Level.SAFE)


def classify_enter(el: Element, f: Facts, text: str) -> Verdict:
    """Enter in a one-line field that now holds `text`."""
    if ADDRESS_BAR.fullmatch(el.name.strip()) or f.process == "explorer.exe" and re.match(r"address|adresse", el.name, re.I):
        if f.process != "explorer.exe":
            return classify_url(text)
        ok = re.fullmatch(r"(?:[a-z]:[\\/]?[^<>|\"*?:]*|[\w ]+)", text.strip(), re.I) and not RUNNABLE_NAME.search(text) and not re.search(r"\s[-/]\w|^(?:cmd|powershell|pwsh|wsl|bash|wt|mshta|rundll32|regsvr32)\b", text.strip(), re.I)
        return Verdict(Level.SAFE if ok else Level.CRITICAL, [] if ok else ["the Explorer address bar can start programs"])
    if re.search(r"search|suche", el.name, re.I) and not is_checkout(f):
        return Verdict(Level.SAFE)
    return Verdict(Level.CRITICAL if _sensitive(f) else Level.RISKY, ["Enter sends this form"])


def classify(a: dict, f: Facts) -> Verdict:
    kind = a.get("action")
    if kind in ("click", "set_text", "type", "key", "hotkey", "scroll", "look") and vault(f.process, f.title):
        return Verdict(Level.HANDOFF, ["a password manager or a password prompt of Windows, only the owner works there"])
    if kind in ("look", "scroll"):
        return Verdict(Level.SAFE)
    if kind == "open_app":
        # name and id come from the Start menu (hands.prepare). Opening is harmless, what follows inside is checked step by step.
        bad = DELETE.search(str(a.get("name", "")))
        return Verdict(Level.CRITICAL if bad else Level.SAFE, ["starts an uninstaller or reset program"] if bad else [])
    if f.process in UAC or not f.process:
        return Verdict(Level.HANDOFF, ["a Windows security prompt needs you"])
    if kind == "click":
        if f.process in TERMINALS:
            return Verdict(Level.RISKY, ["clicks in a terminal"])
        if f.process in IDES and f.element and TOOL_ASKS.search(f.element.name):
            return Verdict(Level.HANDOFF, ["answers a permission question of a coding tool, only the owner does that"])
        if is_db(f) and not f.dialog and f.element and RUN_SQL.search(f.element.name) and not DELETE.search(f.element.name):
            return classify_sql(f.editor_text)
        return classify_activation(f.element, f)
    if kind in ("set_text", "type"):
        el = f.element if kind == "set_text" else f.focused
        if _secret_field(el):
            return Verdict(Level.HANDOFF, ["a password, code or card number is needed"])
        if (v := _typing_target(f)):
            return v
        if el is None:
            return Verdict(Level.RISKY, ["text field cannot be identified"])
        if kind == "set_text" and el.text.strip() and el.role == "document":
            return Verdict(Level.RISKY, ["replaces the text that is already there"])
        text = str(a.get("text", ""))
        in_doc = el.role == "document" and f.process in DOC_APPS  # Word does not say that its page is editable
        if kind == "type" and not el.editable and not in_doc:  # letters are shortcuts here, Space and Enter press the focused button
            if re.search(r"\s", text):
                v = classify_activation(el, f)
                return v if v.level > Level.SAFE else Verdict(Level.RISKY, ["presses the focused element"])
            calc = f.title.strip().lower() in ("calculator", "rechner")
            return Verdict(Level.SAFE if calc else Level.RISKY, [] if calc else ["typing here triggers shortcuts"])
        if re.search(r"[\r\n]", text) and el.role != "document":
            v = classify_enter(el, f, text)
            return v if v.level > Level.SAFE else Verdict(Level.RISKY, ["line break could send the text"])
        return Verdict(Level.SAFE)
    if kind in ("key", "hotkey"):
        if (v := _typing_target(f)):
            return v
        keys = canon(a)
        in_editor = bool(f.focused and f.focused.editable and f.focused.role == "document")
        if is_db(f) and not f.dialog and (keys in (("f5",), ("ctrl", "enter")) or keys == ("enter",) and in_editor):
            return classify_sql(f.editor_text)
        if keys in (("enter",), ("space",)):
            el = f.focused
            if el and el.role == "document" and (el.editable or f.process in DOC_APPS):
                return Verdict(Level.SAFE)
            if el and el.editable:
                if keys == ("space",):
                    return Verdict(Level.SAFE)
                return classify_enter(el, f, el.text)
            return classify_activation(el, f)
        if keys == ("ctrl", "s"):
            ok = f.process in DOC_APPS
            return Verdict(Level.SAFE if ok else Level.RISKY, [] if ok else ["saves changes"])
        if len(keys) == 1 and keys[0] in SAFE_KEYS or keys in SAFE_HOTKEYS:
            return Verdict(Level.SAFE)
        if keys == ("delete",) and f.process == "explorer.exe":
            return Verdict(Level.CRITICAL, ["deletes everything that is selected, number unknown"])
        if keys in HARD_HOTKEYS or _sensitive(f):
            return Verdict(Level.CRITICAL, ["deletes permanently" if keys in HARD_HOTKEYS else f"key combination in a {_sensitive(f)}"])
        return Verdict(Level.RISKY, ["key combination that can close, delete or change something"])
    return Verdict(Level.CRITICAL, ["unknown action"])
