"""Risk of one command line, for Git Bash and for PowerShell. Free only if every word is understood and only looks at things. Everything else asks the owner."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from agent.risk import DB_FILES, Level, Verdict
from places import HERE, OtherComputer, Unclear, git_folder, git_is_plain, holds_secret, looks_like_option, meant, new_file, own, secret

SAFE = Verdict(Level.SAFE)
OWN = Verdict(Level.BLOCKED, ["TinTin's own files are closed for models"])
SECRETS = Verdict(Level.CRITICAL, ["touches passwords, keys or system settings"])
AWAY = Verdict(Level.RISKY, ["reaches another computer"])
CURLY = "\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f"  # PowerShell takes them for quotes

# commands that are free exactly as written
EXACT = re.compile(r"(?:hostname|whoami|systeminfo|ipconfig(?: /all)?|nvidia-smi|(?:python|node|npm|git|docker|claude|pip) (?:--version|-v)|pip list|npm ls|"
                   r"git status(?: -s| -sb| --short| -b)*|git remote -v|git stash list|git branch(?: -a| -r| -v| -vv| --list)*|"
                   r"git log(?: --oneline| --graph| --all| -n \d+| -\d+| [\w][\w./~^-]*)*|"
                   r"docker (?:ps(?: -a)?|images|volume ls|stats --no-stream)|winget (?:search|list|show)(?: [\w.+-]+)*)", re.I)

# --- reading a line -----------------------------------------------------------------------
SINGLE = rf"'[^'\r\n{CURLY}]*'"
DOUBLE = rf"\"(?:[^\"$`\\\r\n{CURLY}]|\\(?=[^\"$`\\\r\n]))*\""
TOKEN = re.compile(rf"(?P<gap>[ \t]+)|(?P<mute>(?:2>&1|[12]?>[ ]?/dev/null|2>[ ]?\$null)(?=[\s;|&]|$))|(?P<join>&&|\|\||;|\||\r?\n)|(?P<word>(?:--[\w-]+=)?(?:{SINGLE}|{DOUBLE})|\+%[\w%:./-]*|[\w./\\:+=,@*?\[\]~^-]+)(?=[\s;|&]|$)")


@dataclass
class Word:
    text: str
    bare: bool = True


def read_line(c: str) -> list[tuple[str, list[Word]]] | None:
    """[(what stands before it, words of one command)]. None: the line holds something that is not plain."""
    parts, at, gap = [("", [])], 0, True
    while at < len(c):
        m = TOKEN.match(c, at)
        if not m:
            return None
        at = m.end()
        if m["join"]:
            parts.append((m["join"].strip() or ";", []))
        elif m["word"]:
            if not gap:  # two pieces without a gap are one word for the shell
                return None
            w = m["word"]
            opt = re.match(r"--[\w-]+=(?=['\"])", w)
            parts[-1][1].append(Word(opt[0] + w[opt.end() + 1:-1] if opt else w[1:-1] if w[0] in "'\"" else w, w[0] not in "'\"" and not opt))
        gap = bool(m["gap"] or m["join"])
    if parts[-1][1] == [] and parts[-1][0] == ";" and len(parts) > 1:
        parts.pop()
    return parts if all(p[1] for p in parts) else None


# --- commands that only look ----------------------------------------------------------------
@dataclass
class Look:
    flags: str = r"(?!)"      # options that stand alone, as a pattern for one whole word
    takes: str = r"(?!)"      # options whose next word is a plain value
    first: int = 0            # so many words are a pattern or text before the files begin
    shows: bool = True        # shows the content of files, so wildcards and passwords matter
    most: int = 99            # more files than this: the last one would be written
    deep: str = r"(?!)"       # options that go through whole folders
    text: bool = False        # the words are only text


_GREP = Look(r"-[abcEFGhHiIlLnoPqrRsvwxz]+|-[ABCm]\d+|--(?:include|exclude|exclude-dir)=.+|--colou?r(?:=\w+)?|--(?:line-number|recursive|ignore-case|files-with-matches|count|fixed-strings|extended-regexp)", r"-[ABCme]", 1, deep=r"-\w*[rR]\w*|--recursive")
_GC = Look(r"(?i)-(?:path|literalpath|raw)", r"(?i)-(?:tail|totalcount|head|first|last|encoding|readcount)")
_SLS = Look(r"(?i)-(?:path|literalpath|simplematch|casesensitive|list|quiet|allmatches|notmatch)", r"(?i)-(?:pattern|context|encoding)", 1)
_ANY = Look(r"[-/][\w-]+(?:=[\w-]+)?", shows=False)
_TEXT = Look(r"-.*", text=True, shows=False)
_PROCESS = Look(r"(?i)-(?:name|id)", shows=False)
LOOKS = {
    "cat": Look(r"-[AbEenstTuv]+|--number|(?i:-(?:path|literalpath|raw))", r"(?i)-(?:tail|totalcount|head|first|encoding)"),
    "head": Look(r"-\d+|-[qv]+|-[nc]-?\d+|--(?:lines|bytes)=-?\d+", r"-[nc]"), "tail": Look(r"-\d+|-[qv]+|-[nc][+-]?\d+|--(?:lines|bytes)=[+-]?\d+", r"-[nc]"),
    "wc": Look(r"-[clLmw]+|--(?:lines|words|bytes|chars)"), "nl": Look(r"-[ab]\w?"), "stat": Look(r"-[Lt]+|--(?:format|printf)=.*", r"-[cf]", shows=False), "du": Look(r"-[abchkmsx]+|-d\d+|--max-depth=\d+|--apparent-size", r"-d", shows=False),
    "df": Look(r"-[ahkT]+", shows=False), "basename": _TEXT, "dirname": _TEXT, "realpath": Look(r"-[emsqz]+", shows=False), "which": _TEXT, "true": _TEXT, "pwd": Look(r"-[LPW]", shows=False, most=0),
    "sort": Look(r"-[bdfghiMnrRuVz]+|-k[\d.,\w]+|-t.?|--(?:reverse|numeric-sort|unique)", r"-[kt]"), "uniq": Look(r"-[cdiu]+|--count", most=1), "cut": Look(r"-[dfcb].+|-s", r"-[dfcb]"),
    "tr": Look(r"-[cdsC]+", text=True, shows=False), "diff": Look(r"-[abBiNpqsuwy]+|-U\d+|--(?:brief|unified(?:=\d+)?|side-by-side)"), "cmp": Look(r"-[bls]+"), "md5sum": Look(r"-[bt]"), "sha1sum": Look(r"-[bt]"), "sha256sum": Look(r"-[bt]"),
    "grep": _GREP, "egrep": _GREP, "fgrep": _GREP,
    "rg": Look(r"-[cFHhiIlLnNoPSsuvwx]+|-[ABCm]\d+|--(?:files|hidden|no-ignore|json|count|line-number|ignore-case|files-with-matches)|--(?:glob|type)=.+", r"-[ABCmteg]", 1, deep=r".*"),
    "ls": _ANY, "dir": _ANY, "tree": Look(r"-[adfhLs]+|/[afAF]", r"-L", shows=False), "gci": _ANY, "get-childitem": _ANY, "get-item": _ANY, "gi": _ANY, "test-path": _ANY, "resolve-path": _ANY, "split-path": _ANY,
    "echo": _TEXT, "write-output": _TEXT, "write-host": _TEXT, "get-date": _TEXT, "date": Look(r"-u|-R|-I\w*|--(?:iso-8601(?:=\w+)?|utc)|\+.*", r"-d", shows=False, most=0),
    "get-content": _GC, "gc": _GC, "type": _GC, "select-string": _SLS, "sls": _SLS, "findstr": Look(r"(?i)/[beilnprvxm]+", first=1),
    **{n: Look(r"-.*", text=True, shows=False) for n in ("measure-object", "select-object", "sort-object", "where-object", "format-table", "format-list", "out-string", "out-null", "measure", "select", "where", "ft", "fl")},
    "get-location": Look(most=0), "get-process": _PROCESS, "get-service": _PROCESS, "get-computerinfo": Look(most=0), "get-psdrive": _TEXT, "get-volume": Look(most=0), "tasklist": Look(r"(?i)/(?:v|svc|nh)", r"(?i)/(?:fi|fo)", shows=False, most=0),
}
POWERSHELL_READERS = {"gc", "get-content", "type", "cat", "select-string", "sls"}  # take file names from the command before them
FIND_TESTS = {**dict.fromkeys(("-empty", "-not", "-o", "-a", "-or", "-and", "-print", "-print0", "-ls", "-readable", "-true", "-daystart", "-prune"), 0),
              **dict.fromkeys(("-name", "-iname", "-path", "-ipath", "-type", "-maxdepth", "-mindepth", "-size", "-mtime", "-mmin", "-atime", "-ctime", "-regex", "-iregex", "-regextype", "-printf"), 1)}


def check(word: Word, folder: Path, names_only: bool = False) -> Verdict:
    """One word that may be a file or folder."""
    for piece in word.text.split(","):  # PowerShell: a,b are two files
        try:
            hits = meant(piece, folder, word.bare, names_only) if piece else []
        except OtherComputer:
            return AWAY
        for h in hits:
            if own(h):
                return OWN
            if secret(str(h)) or secret(str(h.resolve())):
                return SECRETS
    return SAFE


def worst(*all_: Verdict) -> Verdict:
    return max(all_, key=lambda v: v.level, default=SAFE)


def expands(w: Word) -> bool:
    """Git Bash replaces it by file names before the command sees it."""
    return w.bare and bool(re.search(r"[*?\[]", w.text))


def look(name: str, args: list[Word], folder: Path, piped: str) -> Verdict | None:
    """A command from the table above. None: an option that is not known to be harmless."""
    s, words, deep, include, i, seen = LOOKS[name], [], False, [], 0, []
    if name in POWERSHELL_READERS and piped and piped not in POWERSHELL_READERS:
        return None
    while i < len(args):
        a = args[i]
        if re.match(r"[-+]|/[A-Za-z]+$", a.text) and not (s.text and not a.text.startswith("-")) and not re.fullmatch(r"/[A-Za-z]", a.text) or name in ("findstr", "tasklist", "tree") and a.text.startswith("/"):
            if "\\" in a.text and not s.text:
                return None
            if re.fullmatch(s.takes, a.text):
                if i + 1 < len(args) and expands(args[i + 1]):
                    return None
                seen.append(a.text)
                i += 2
                continue
            if not re.fullmatch(s.flags, a.text):
                return None
            deep |= bool(re.fullmatch(s.deep, a.text))
            if m := re.match(r"--(?:include|glob)=(.+)", a.text):
                include.append(m[1])
        else:
            words.append(a)
        i += 1
    if any(w.bare and re.search(r"[*?\[]", w.text) and looks_like_option(w.text, folder) for w in args):
        return None
    if s.text:  # only a wildcard outside of quotes looks at the disk
        return worst(*(check(w, folder, True) for w in words if w.bare and re.search(r"[*?\[]", w.text)), *(AWAY for w in words if re.match(r"[\\/]{2}", w.text)))
    first = 0 if any(re.fullmatch(r"(?i)-e|-pattern", x) for x in seen) or any(re.fullmatch(r"(?i)-(?:literal)?path", a.text) for a in args) else s.first
    if name == "rg" and any(a.text == "--files" for a in args):
        first = 0
    pattern, files = words[:first], words[first:]
    if any(expands(w) for w in pattern):  # `grep .*` becomes `grep .editorconfig .env`
        return None
    if len(files) > s.most or s.most < 99 and any(re.search(r"[*?\[]", w.text) for w in files):
        return None
    v = worst(*(check(w, folder, not s.shows) for w in files))
    if v.level > Level.SAFE or not s.shows:
        return v
    places = [h for w in files for p in w.text.split(",") if p for h in meant(p, folder, w.bare)] or ([folder] if name == "rg" and not piped or deep and not piped else [])
    for p in places:
        if p.is_dir() and (deep or name in ("rg", "diff")):
            if v := searches(p, include, [w.text for w in pattern]):
                return v
    return SAFE


def searches(folder: Path, include: list[str], patterns: list[str]) -> Verdict | None:
    """A search through a whole folder shows lines of files that nobody named."""
    if own(folder) or _holds(folder, HERE):
        return Verdict(Level.BLOCKED, ["search in a narrower folder, this one holds protected files"])
    if any(LOOKS_FOR_KEYS.search(p) for p in patterns):
        return Verdict(Level.RISKY, ["searches files for passwords or keys"])
    if name := holds_secret(folder, include):
        return Verdict(Level.RISKY, ["searches a very large folder, files with passwords could be in it" if name == "?" else f"searches a folder with a password or key file in it: {name}"])
    return None


def _holds(folder: Path, inner: Path) -> bool:
    return inner.resolve().is_relative_to(folder.resolve())


LOOKS_FOR_KEYS = re.compile(r"key|token|secret|passw|kennwort|credential|bearer|sk-|\bpin\b|iban", re.I)


def find(args: list[Word], folder: Path) -> Verdict | None:
    i, v = 0, SAFE
    if any(expands(a) for a in args):
        return None
    while i < len(args) and not args[i].text.startswith("-"):
        if re.search(r"[*?]", args[i].text):
            return None
        v = worst(v, check(args[i], folder, True))
        i += 1
    while i < len(args):
        n = FIND_TESTS.get(args[i].text)
        if n is None or i + n >= len(args):
            return None
        i += 1 + n
    return v


def git(args: list[Word], folder: Path) -> Verdict | None:
    if len(args) > 2 and args[0].text == "-C":
        v = check(args[1], folder, True)
        if v.level > Level.SAFE:
            return v
        folder, args = meant(args[1].text, folder, args[1].bare)[0], args[2:]
    if not all(a.bare for a in args) or not EXACT.fullmatch("git " + " ".join(a.text for a in args)):
        return None
    if any(secret(a.text) for a in args):
        return SECRETS
    if any(".." in a.text.split("/") for a in args) or args[0].text == "diff" and not git_folder(folder):  # then it compares any two places on the disk
        return None
    return SAFE if git_is_plain(folder) else Verdict(Level.RISKY, ["this git folder has settings that can start programs"])


CHANGE_FOLDER = {"cd", "set-location", "pushd", "sl"}
REMOVE = {"rm", "del", "erase", "ri", "remove-item", "unlink"}


def remove(name: str, args: list[Word], folder: Path, home: Path) -> tuple[Verdict | None, list[str]]:
    """A few files that are named one by one. Folders, wildcards, databases and password files stay critical."""
    files, plain = [], False
    for a in args:
        if a.bare and a.text == "--":
            plain = True
        elif a.text.startswith("-") and not plain:
            if not re.fullmatch(r"-[fiv]+|(?i:-(?:force|literalpath|path))", a.text):
                return None, []
        else:
            files.append(a)
    gone = []
    for a in files:
        if re.search(r"[*?\[\],]", a.text):
            return None, []
        paths = meant(a.text, folder, a.bare)
        if any(own(p) for p in paths):
            return OWN, []
        if len({p.resolve() for p in paths if p.exists()}) != 1:  # not there, or both ways of reading it exist
            return None, []
        p = next(p for p in paths if p.exists())
        if not p.is_file() or secret(str(p.resolve())) or p.suffix.lower() in DB_FILES:
            return None, []
        gone.append(p.name if p.parent.resolve() == home.resolve() else p.resolve().as_posix())
    return (SAFE if gone else None), gone


def make_folder(args: list[Word], folder: Path) -> Verdict | None:
    v = SAFE
    for a in args:
        if a.bare and a.text in ("-p", "-v", "-pv"):
            continue
        if a.text.startswith("-") or re.search(r"[*?\[\],]", a.text):
            return None
        v = worst(v, check(a, folder))
        for p in meant(a.text, folder, a.bare):
            level, why = new_file(p, a.text, folder=True)
            v = worst(v, Verdict(Level(level), [why] if why else []))
    return v


def judge_plain(c: str, folder: Path) -> Verdict | None:
    """The verdict on a line that is understood completely, else None."""
    line, home, v, gone, before = read_line(c), folder, SAFE, [], ""
    if line is None:
        return None
    try:
        for n, (join, words) in enumerate(line):
            name = words[0].text.lower().removesuffix(".exe")
            piped, before = (before if join == "|" else ""), name
            if not words[0].bare or "\\" in name or "/" in name:
                return None
            args, got = words[1:], None
            if name != "date" and any(w.bare and "%" in w.text for w in args):  # a variable in the old Windows shell
                return None
            if EXACT.fullmatch(" ".join(w.text for w in words)) and name != "git" and all(w.bare for w in words):
                got = SAFE
            elif name in CHANGE_FOLDER:
                # it counts for the rest of the line only when it surely runs, and not inside a pipe
                if n and line[n - 1][1][0].text.lower() not in CHANGE_FOLDER and join != ";" or join in ("|", "||") or n + 1 < len(line) and line[n + 1][0] in ("|", "||"):
                    return None
                if len(args) != 1 or re.search(r"[*?\[\],]|^[-+]", args[0].text):
                    return None
                got = check(args[0], folder, True)
                to = {p.resolve() for p in meant(args[0].text, folder, args[0].bare) if p.is_dir()}
                if len(to) != 1:
                    return None
                folder = to.pop()
            elif name in REMOVE:
                got, files = remove(name, args, folder, home)
                gone += files
            elif name in LOOKS:
                got = look(name, args, folder, piped)
            elif name == "find":
                got = find(args, folder)
            elif name == "git":
                got = git(args, folder)
            elif name in ("mkdir", "md"):
                got = make_folder(args, folder)
            if got is None:
                return None
            v = worst(v, got)
    except (Unclear, OSError, ValueError):
        return None
    if len(gone) > 3:
        return None
    return worst(v, Verdict(Level.RISKY, [f"deletes {' and '.join(gone)} for good"])) if gone else v


# --- everything else --------------------------------------------------------------------------
DANGER = re.compile(r"""\b(?:remove-\w+|rm|rmdir|rd|del|erase|ri|unlink|clear-\w+|format(?:-volume)?|diskpart|bcdedit|cipher|sdelete|shred|truncate|dropdb|drop|delete|prune|purge|uninstall|unregister-\w+|rmtree|rmdirs|removedirs|robocopy|rsync|dd|mkfs\w*|xargs|
    reg|regedit|set-itemproperty|new-itemproperty|set-executionpolicy|set-mppreference|add-mppreference|netsh|net1?|schtasks|crontab|register-\w+|new-service|set-service|stop-service|disable-\w+|enable-\w+|sc|takeown|icacls|cacls|setx|mklink|new-localuser|add-localgroupmember|
    invoke-\w+|iex|iwr|irm|icm|curl|wget|certutil|bitsadmin|start-bitstransfer|encodedcommand|frombase64string|base64|add-type|new-object|eval|npx|uvx|bunx|pipx|msiexec|printenv|environ|getenv|get-variable|declare|dockerenv|
    stop-computer|restart-computer|shutdown|stop-process|taskkill|kill|pkill|runas|sudo|mshta|rundll32|regsvr32|wmic|psql|sqlcmd|mysql|sqlite3|mongosh?|send-mailmessage|scp|sftp|ssh|ftp|telnet|nc|ncat|socat|vssadmin|
    urllib|requests|urlopen|socket|fetch|xmlhttp|webclient|subprocess|os\.system|child_process|ctypes)\b
    |-verb\s+runas|\s-e(?:nc\w*|c)?\s+[a-z0-9+/=]{16,}|\s-enc?\b|--force\b|\s-f\b|reset\s+--hard|\bclean\s+-|\bpush\b|\bdown\s+-v|\bvolumes?\b|\[(?:char|convert|system|io|net|reflection)|[`]|\$\(|<\(|/dev/(?!null)|/proc\b|start\smenu.+startup
    |--(?:to-command|checkpoint-action|use-compress-program|rsh-command|rmt-command|unzip-command|info-script|new-volume-script)\b|\btar\b[^\n;|&]*\s-\w*(?-i:[IF])\b|\bzip\b[^\n;|&]*\s-TT\b
    |\s-(?:delete|exec|execdir|ok|okdir|fprint\w*|fls)\b|\bgit\b.*\bconfig\b|\bgit\s+-c\b|\bcore\.|\|\s*&?\s*(?:ba|z|da|k)?sh\b|\|\s*(?:python\w*|py|node|perl|ruby|php|powershell|pwsh|cmd)\b
    |\b(?:pip3?|npm|pnpm|yarn|bun|cargo|gem|go|winget|choco|scoop)\b.*(?:://|git\+|\s\.{0,2}[\\/]|\s[a-z]:[\\/]|\.(?:whl|tgz|tar|zip)|--(?:extra-)?index-url|\s-i\s|--registry|--source|--manifest)
    |\bgit\b[^\n;|&]*\s(?:--ou\w*|--ext-diff|--textconv|(?-i:-[a-zA-Z]*D[a-zA-Z]*)\b)
    |(?:^|[;&|\n]\s*)(?!\S*[\\/](?:python\w*|py|node|npm|git|pytest)(?:\.exe|\.cmd)?\s)[^\s;|&]*[\\/][^\s;|&]*\.(?:ps1|bat|cmd|exe|com|vbs|js|msi|scr)\b
    |(?:^|[;&|(\n]\s*)(?:env|set|export|ls\s+env:|dir\s+env:|gci\s+env:)\s*(?:$|[;&|)\n]|-)|(?:^|[;&|\n]\s*)[&.]?\s*\$(?!\w+\s*=)""", re.I | re.X)
PROVIDER = re.compile(r"\b(?:env|hklm|hkcu|hkey_\w+|cert|variable|function|alias|wsman|registry)::?(?=[\\/\w]|\s|$)|\$\{?env:|::", re.I)
HOME_FOLDER = re.compile(r"\$\{?(?:env:)?(?:userprofile|home)\}?(?=[\\/]|\s|$|[\"'])", re.I)
PLACE = re.compile(r"\$env:(?:appdata|localappdata|temp|public|programfiles)(?=[\\/]|\s|$)", re.I)


def judge_unknown(c: str, folder: Path) -> Verdict:
    """Not understood completely: at least one yes, and two as soon as anything in it looks dangerous."""
    c = PLACE.sub("~/AppData", HOME_FOLDER.sub("~", c))
    away = False
    joined = re.sub(r"[\"'`^]", "", c)  # .e"n"v is .env
    for w in {w for text in (c, joined) for cut in (r"[\s\"'`;|&()<>{},]+", r"[\s\"'`;|&()<>{}=,]+", r"[\"']") for w in re.split(cut, text) if w and len(w) < 400}:
        if secret(w):
            return SECRETS
        if elsewhere_word(w):
            away = True
            continue
        try:
            for bare in (True, False):
                hits = meant(w, folder, bare) if re.search(r"[\\/.*?]", w) else []
                if any(own(h) for h in hits):
                    return OWN
                if any(secret(str(h.resolve())) for h in hits):
                    return SECRETS
        except (Unclear, OSError, ValueError):
            pass
    naked = re.sub(r"[\\^\"'`]", "", c)  # r\m, r"m" and r^m are rm
    if PROVIDER.search(re.sub(r"https?://", "", c)):
        return SECRETS
    if DANGER.search(c) or DANGER.search(naked):
        return Verdict(Level.CRITICAL, ["runs a command that can delete, send or change important things"])
    return Verdict(Level.RISKY, ["runs a command that is not known to be harmless", *(AWAY.reasons if away else [])])


def elsewhere_word(w: str) -> bool:
    return bool(re.match(r"(?:[\\/]{2}|\\\\)[\w.-]+", w))


# --- coding tools ----------------------------------------------------------------------------------
# They work through coding.py: there the question names project and task, and none of their own questions is skipped.
TOOLS = {"claude", "codex", "opencode", "opencode2", "gemini", "copilot"}
NO_QUESTIONS = re.compile(r"dangerously-|bypassPermissions|danger-full-access|approve-for-me|--yolo\b|/permission/\S+/reply|\bopencode\b.*\s--auto\b", re.I)
BEFORE = {"then", "do", "else", "elif", "if", "while", "until", "!", "exec", "command", "builtin", "time", "nohup", "env", "sudo", "winpty", "&"}  # the next word is the program
RUNNERS = {"sh", "bash", "zsh", "dash", "ksh", "eval", "cmd", "powershell", "pwsh", "iex", "invoke-expression", "xargs", "trap", "wsl", "source", "."}  # what they are given is a command
READS_CODE = RUNNERS | {"python", "python3", "py", "node", "perl", "ruby", "php"}
TEXTS = {"grep", "egrep", "fgrep", "rg", "findstr", "select-string", "sls", "echo", "printf", "write-output", "write-host"}  # what they are given is only text
GIT_TEXTS = {"commit", "log", "tag", "show", "diff"}


@dataclass
class Part:
    """One simple command as the shell sees it, quotes taken away."""
    join: str
    words: list[str] = field(default_factory=list)
    quoted: list[str] = field(default_factory=list)  # what stood in quotes

    @property
    def program(self) -> tuple[str, list[str]]:
        rest = list(self.words)
        while rest and (rest[0].lower() in BEFORE or re.match(r"\w+\+?=", rest[0])):
            rest.pop(0)
        return (re.sub(r"\.(?:exe|cmd|ps1|bat)$", "", re.split(r"[\\/]", rest[0].lower())[-1]), rest[1:]) if rest else ("", [])


def taken_apart(c: str) -> tuple[list[Part], list[str]]:
    """(commands, texts inside that are run as commands too). Also right for a line that `read_line` gives up on."""
    parts, inner, word, at = [Part("")], [], None, 0
    while at < len(c):
        x = c[at]
        if x == "\\" and c[at + 1:at + 2] in ("'", '"', "`"):  # an ordinary letter here, no quote begins
            word, at = (word or "") + c[at + 1], at + 2
            continue
        if x in "'\"`":
            end = at + 1
            while end < len(c) and c[end] != x:
                end += 2 if c[end] == "\\" and x != "'" else 1
            text = c[at + 1:end]
            if end >= len(c) or x == "`":  # without its end it may be no quote at all
                inner.append(text)
            if x != "`":
                parts[-1].quoted.append(text)
                word = (word or "") + text
            if x == '"':
                inner += [m[1] or m[2] for m in re.finditer(r"\$\((.*)\)|`([^`]*)`", text, re.S)]
            at = end + 1
            continue
        if x == "#" and word is None:  # a remark up to the end of the line
            at = c.find("\n", at) if "\n" in c[at:] else len(c)
            continue
        if x in " \t\r<>" or x in ";|&\n(){}":
            if word is not None:
                parts[-1].words.append(word)
                word = None
            if x in ";|&\n(){}" and not (x == "&" and c[at - 1:at] == ">"):
                parts.append(Part(x))
        else:
            word = (word or "") + x
        at += 1
    if word is not None:
        parts[-1].words.append(word)
    return [p for p in parts if p.words], inner


def starts_tool(c: str, depth: int = 0) -> bool:
    """Does this line start a coding tool itself, or switch off its questions? Words about a tool, as in a search or a commit message, do not count."""
    if depth > 4:
        return True
    parts, inner = taken_apart(c)
    for i, p in enumerate(parts):
        name, args = p.program
        if TOOLS & {name, re.sub(r"[\\^]", "", p.words[0].lower())} and not (args[:1] and args[0] in ("--version", "--help", "-v", "-h") and set(args[1:]) <= {"1", "2", "/dev/null"}):
            return True
        text = (name in TEXTS and not any(a.startswith("--pre") for a in args) or name == "git" and args[:1] and args[0] in GIT_TEXTS)
        fed = i + 1 < len(parts) and parts[i + 1].join == "|" and parts[i + 1].program[0] in READS_CODE
        if text and not fed:
            continue
        line = " ".join(p.words)
        if NO_QUESTIONS.search(line) or NO_QUESTIONS.search(re.sub(r"[\\^]", "", line)):
            return True
        if name in RUNNERS or text:
            while args and re.match(r"[-/]\w+$", args[0]):
                args = args[1:]
            inner += [*p.quoted, " ".join(args)]
    return any(starts_tool(x, depth + 1) for x in inner if x.strip())


OWN_TOOLS = re.compile(r"\b(?:pc|coding)\.py\b", re.I)
UNSURE_PLACE = re.compile(r"[$`*?\[]|~\d|(?:^|[\s;&|(])(?:cd|chdir|pushd|popd|set-location|sl)\s", re.I)


def judge_line(c: str, folder: Path) -> Verdict:
    if elsewhere_word(str(folder)):
        return AWAY
    if own(folder):
        return OWN
    bare = re.sub(r"[\"'`^]|\\(?=\w)", "", c)
    if re.search(rf"(?<![\w-]){re.escape(HERE.name)}(?![\w-])|opencode_server|server_password", bare + "\n" + c, re.I):
        return OWN
    v = judge_plain(c, folder)
    if v is not None:
        return v
    if OWN_TOOLS.search(bare + "\n" + c) and UNSURE_PLACE.search(c):  # a file of that name in a project is fine, but here the place cannot be told
        return OWN
    if starts_tool(c):
        return Verdict(Level.BLOCKED, ["coding tools are used through coding.py, see the rules"])
    return judge_unknown(c, folder)
