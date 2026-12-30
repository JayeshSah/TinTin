"""Which file does a word of a command really mean, and may a model touch it? Pure checks on names and on the disk, nothing is changed."""
from __future__ import annotations

import glob
import os
import re
import time
from pathlib import Path, PurePath

from agent.risk import RUNNABLE, is_secret

HERE = Path(__file__).resolve().parent
MORE_SECRETS = re.compile(r"(?:^|[\\/])(?:[._]netrc|\.npmrc|\.pypirc|\.pgpass|\.my\.cnf|\.kube|\.docker|\.azure|\.gcloud|\.copilot|\.gemini|\.codex|\.antigravity|\.config[\\/](?:gh|gcloud)|\.git-credentials|\.git[\\/]config|rclone\.conf|web data|local state|"
                          r"key4\.db|logins\.json|places\.sqlite|\.[a-z]*_?history|consolehost_history\.txt|[^\\/]*(?:credential|secret|passw|kennwort|api[_-]?key)[^\\/]*\.(?:md|html?|csv|docx?|xlsx?|txt|json|ya?ml))(?:$|[\\/])", re.I)
# These run by themselves later: a harmless looking command would start what stands in them.
RUNS_LATER = re.compile(r"(?:^|/)(?:\.git|\.husky|\.vscode|\.opencode)(?:/|$)|(?:^|/)(?:\.(?:bash\w*|zsh\w*|z?profile|inputrc|gitconfig|gitattributes|gitmodules|npmrc|envrc|curlrc|wgetrc)|autorun\.inf|opencode\.jsonc?|\.mcp\.json|"
                        r"[^/]*profile\.ps1|[^/]*\.(?:pth|pyc|pyo|pyd|scf|searchconnector-ms|library-ms)|(?:site|user)customize\.py|desktop\.ini)$|/startup/|/config/git/", re.I)
# Only these are free. All others can hold a program, or settings that make a harmless program run something.
JUST_DATA = {*""".txt .md .rst .csv .tsv .json .jsonl .xml .yaml .yml .html .htm .css .scss .svg .log .srt .vtt .ics .vcf .tex .bib .diff .patch .geojson .gpx .kml .ipynb .eml
             .png .jpg .jpeg .gif .webp .bmp .ico .tif .tiff .heic .avif .pdf .docx .xlsx .pptx .odt .ods .odp .rtf .epub .wav .mp3 .ogg .flac .m4a .opus .mp4 .webm .mkv .mov .avi
             .ttf .otf .woff .woff2""".split()}
RUNS_BY_NAME = re.compile(r"(?:^|/)(?:package|composer|deno|bunfig|turbo|nx|project|angular|lerna|tasks|launch|settings|devcontainer|\.[^/]*)\.jsonc?$|(?:^|/)(?:\.[^/]*|[^/]*compose[^/]*|action|\.?gitlab-ci|taskfile|lefthook|cloudbuild|azure-pipelines|appveyor|environment|mkdocs|_config)\.ya?ml$|/\.github/|\.csproj$|\.xaml$|(?:^|/)(?:requirements|constraints|cmakelists)[^/]*\.txt$", re.I)
ORDERS = re.compile(r"(?:^|/)(?:claude(?:\.local)?|agents|gemini|skill)\.md$", re.I)  # instructions for other AI programs
SETTINGS = re.compile(r"^[a-z]:/(?:windows|program files(?: \(x86\))?|programdata)(?:/|$)|/appdata/(?!local/temp/)", re.I)
WALK_S, WALK_MOST = 1.0, 40_000


class Unclear(Exception):
    """It cannot be told which file this is, so the owner decides."""


class OtherComputer(Unclear):
    pass


def secret(path: str) -> bool:
    return bool(is_secret(path) or MORE_SECRETS.search(path))


def inside(path: Path, folder: Path) -> bool:
    try:
        return path.resolve().is_relative_to(folder.resolve())
    except (OSError, ValueError):
        return True  # cannot be checked: treat it as protected


def own(path: Path) -> bool:
    """Jarvis' program, rules, logins and history."""
    return inside(path, HERE) or inside(path, HERE.parent / "hey-jarvis")


def elsewhere(text: str) -> bool:
    r"""\\server\share, also in the disguise of \\?\ and \\.\ paths. Only looking there already hands over the Windows sign-in."""
    return bool(re.match(r"[\\/]{2}", text.strip("\"'")))


def windows_device_path(text: str) -> bool:
    """Windows device and extended-length namespaces are blocked, not owner-approved remote paths."""
    return bool(re.match(r"^(?:\\\\[?.]|//[?.])[\\/]", text.strip("\"'")))


def odd(text: str) -> bool:
    """Names that Windows reads differently from what is written: short names, hidden second contents, dots and blanks at the end."""
    rest = re.sub(r"^[A-Za-z]:(?=[\\/]|$)", "", text)
    return bool(":" in rest or re.search(r"~\d", rest) or any(p.strip(".") and p != p.rstrip(" .") for p in re.split(r"[\\/]", rest)))


def meant(text: str, folder: Path, bare: bool = True, names_only: bool = False) -> list[Path]:
    """All files a word can mean, in Git Bash and in PowerShell. Wildcards are looked up on the disk."""
    if elsewhere(text):
        raise OtherComputer
    out: list[Path] = []
    for t in {text.replace("\\", "/"), *([text.replace("\\", "")] if bare and "\\" in text else [])}:
        if elsewhere(t):
            raise OtherComputer
        if "\\" in text and "/" not in t and re.match(r"[A-Za-z]:[^/]", t) and not (folder / t[2:]).exists():
            continue  # C:\a\b without its backslashes: there is no such file
        if m := re.match(r"/([A-Za-z])(?=/|$)", t):
            t = f"{m[1]}:{t[2:] or '/'}"
        elif t.startswith("/"):
            raise Unclear
        if t == "~" or t.startswith("~/"):
            t = Path.home().as_posix() + t[1:]
        if t.startswith("~") or odd(t):
            raise Unclear
        if not re.search(r"[*?\[\]]", t):
            out.append(folder / t)
        elif names_only:
            out.append(folder / re.split(r"[^/]*[*?\[\]]", t)[0])
        elif re.search(r"[\[\]]|\*\*", t):
            raise Unclear
        else:
            for i, hit in enumerate(glob.iglob(t, root_dir=folder, include_hidden=True)):
                if i > 500:
                    raise Unclear
                out.append(folder / hit)
    return out


def wanted_names(include: list[str]) -> list[str]:
    """*.{ts,tsx} is two patterns. Empty: every file."""
    out = []
    for p in (p for p in include if p and not p.startswith("!")):
        m = re.fullmatch(r"([^{}]*)\{([^{}]*)\}([^{}]*)", p)
        out += [m[1] + x + m[3] for x in m[2].split(",")] if m else ["*"] if re.search(r"[{}\[\]]", p) else [p]
    return [p.lower().split("/")[-1] for p in out]


def looks_like_option(text: str, folder: Path) -> bool:
    """`sort *` in a folder with a file named --output=x: the shell hands the name over as an option."""
    return text[:1] in "*?[-" and any(h.startswith("-") for h in glob.iglob(text, root_dir=folder, include_hidden=True))


def holds_secret(folder: Path, include: list[str] = ()) -> str:
    """The name of a file with passwords or keys below this folder that a search would open. "?" = too large to look through."""
    from fnmatch import fnmatch
    end, seen = time.monotonic() + WALK_S, 0
    wanted = wanted_names(list(include))
    if folder.is_file():
        return folder.name if secret(str(folder.resolve())) else ""
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d != "node_modules"]
        for f in files:
            seen += 1
            if secret(os.path.join(root, f)) and (not wanted or any(fnmatch(f.lower(), w) for w in wanted)):
                return f
        if seen > WALK_MOST or time.monotonic() > end:
            return "?"
    return ""


def new_file(path: Path, name: str, folder: bool = False) -> tuple[int, str]:
    """(0 free, 1 one yes, 2 two) for a file that does not exist yet."""
    real = path.resolve().as_posix()
    if odd(name):
        return 2, "has a name that Windows reads differently"
    if RUNS_LATER.search(real):
        return 2, "writes a file that other programs run by themselves"
    if name.replace("\\", "/").split("/")[-1].startswith("-"):
        return 1, "has a name that commands could take for an option"
    if ORDERS.search(real):
        return 1, "writes instructions for other AI programs"
    home = Path.home().resolve().as_posix()
    if SETTINGS.search(real) or real.lower().startswith(home.lower() + "/."):
        return 1, "writes into the settings of Windows or of a program"
    if not inside(path, Path.home()):
        return 1, "writes outside of your own folders"
    if PurePath(real).suffix.lower() in RUNNABLE:
        return 1, "writes a program or script file"
    if not folder and PurePath(real).suffix.lower() not in JUST_DATA or RUNS_BY_NAME.search(real):
        return 1, "writes a kind of file that can hold a program or settings"
    return 0, ""


# --- git: a folder can hold settings that start programs as soon as somebody looks at it
GIT_RUNS = re.compile(r"^\s*\[\s*(?:include|filter|diff|alias|credential|gpg|merge|url|pager)|fsmonitor|hookspath|sshcommand|pager|editor|external|textconv|askpass|\bcommand\b|\bworktree\b|\bproxy\b", re.I | re.M)


def git_folder(folder: Path) -> Path | None:
    return next((d for d in (folder.resolve(), *folder.resolve().parents) if (d / ".git").exists()), None)


def git_is_plain(folder: Path) -> bool:
    folder = folder.resolve()
    for d in (folder, *folder.parents):
        g = d / ".git"
        if g.is_dir():
            try:
                return not GIT_RUNS.search((g / "config").read_text("utf8", "replace")) and not (g / "config.worktree").exists() and not (g / "commondir").exists()
            except OSError:
                return False
        if g.exists() or (d / "HEAD").exists():
            return False
    return True
