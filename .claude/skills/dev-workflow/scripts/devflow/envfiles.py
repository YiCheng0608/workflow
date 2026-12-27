"""哪些工具呼叫會讀寫 .env 或代理的登入檔。提到名稱就算，寧可多擋；只看 .env.example 可以。

看不到的：拼出來的名稱、變數裡的路徑、程式自己去開（load_dotenv、compose 的 env_file）。"""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path

from . import shell

# 前後要是分隔字，process.env、.envrc 不算；結尾的 * ? 會展開到 .env
_NAME = re.compile(r"(?:^|[\s'\"`=:/\\<>(,@{\[])(\.env(?:\.[\w.*?-]*|[*?]+)?)(?=$|[\s'\"`/\\)>,;:|&}\]])", re.I)
_LOGIN = re.compile(r"(?:\.codex|\$\{?CODEX_HOME\b[^/\\]*)[/\\]auth\.json|\.claude[/\\]\.credentials\.json", re.I)
INTERPRETER = re.compile(r"(?:python[\d.]*|py|node|deno|bun|ruby|perl|php)$")
SEARCH = {"grep", "egrep", "fgrep", "zgrep", "rg", "sed", "awk", "perl"}
LIMIT = 50000


def is_name(name: str) -> bool:
    name = name.lower()
    return name == ".env" or name.startswith(".env.") and not name.endswith(".example")


def mention(text: str) -> str:
    """文字裡提到的 .env 或登入檔；沒有是 ""。"""
    for m in _NAME.finditer(text):
        if is_name(m[1].rstrip("*?")):
            return m[1]
    m = _LOGIN.search(text)
    return m[0] if m else ""


def _braces(glob: str) -> list[str]:
    m = re.search(r"\{([^{}]*)\}", glob)
    return [y for x in m[1].split(",") for y in _braces(glob[:m.start()] + x + glob[m.end():])] if m else [glob]


def fits(glob: str, name: str) -> bool:
    return any(fnmatch.fnmatchcase(name.lower(), g.rsplit("/", 1)[-1].lower()) for g in _braces(glob))


def under(folder: Path, listed: list[str] | None = None) -> list[str]:
    """folder 底下的 .env；listed 是只看這些檔（Git 沒忽略的）。太多項目時丟 ValueError。"""
    if listed is not None:
        return [x for x in listed if is_name(x.rsplit("/", 1)[-1])]
    found, seen = [], 0
    for here, folders, files in os.walk(folder):
        if ".git" in folders:
            folders.remove(".git")
        seen += len(folders) + len(files)
        if seen > LIMIT:
            raise ValueError
        found += [os.path.join(here, f) for f in files if is_name(f)]
    return found


def reads_everything(name: str, args: list[str], text: str) -> bool:
    """這個命令會不會打開目錄底下的每個檔。rg 預設跳過隱藏檔；git grep 只看追蹤的檔。"""
    short = "".join(a[1:] for a in args if re.fullmatch(r"-[A-Za-z.]+", a))
    long = {a.partition("=")[0] for a in args if a.startswith("--")}
    if name in ("grep", "egrep", "fgrep", "zgrep"):
        return bool(re.search("[rR]", short)) or bool(long & {"--recursive", "--dereference-recursive"}) or "--directories=recurse" in args
    if name == "rg":
        return short.count("u") > 1 or "." in short or "--hidden" in long or any(x.startswith("--no-ignore") for x in long)
    if name == "git":
        return "grep" in args and bool(long & {"--no-index", "--untracked"})
    if name == "find":
        asked = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-name", "-iname")]
        opens = {"-exec", "-execdir", "-ok", "-okdir"} & set(args) or re.search(r"\|\s*xargs\b", text)
        return bool(opens) and not {"rm", "-delete"} & set(args) and (not asked or any(fits(g, n) for g in asked for n in (".env", ".env.local")))
    if name in ("cp", "scp"):
        return bool(re.search("[rRa]", short)) or bool(long & {"--recursive", "--archive"})
    if name == "tar":  # 解開與列出不讀目錄
        return bool(re.search("[cru]", args[0] if args else "")) or bool(long & {"--create", "--append", "--update"})
    return name in ("zip", "7z", "rsync")


def denial(command: shell.Command, text: str, resolve) -> str:
    """這一段命令為什麼不行；"" 是可以。resolve 把字換成路徑。"""
    name, args = command[0], command[1:]
    for word in [*command, *(x for op, x in command.redirects)]:
        if hit := mention(word):
            return f"命令提到 {hit}"
        if not re.search(r"[*?\[$`(]", word) and "/" in word or word in args and not word.startswith("-"):
            real = resolve(word) if len(word) < 1024 and "\n" not in word and "\0" not in word else None
            if real and is_name(real.name) and real.exists():
                return f"{word} 就是 {real.name}"
    if INTERPRETER.match(name) and (hit := mention(text)):
        return f"交給 {name} 的內容提到 {hit}"
    for word in args if name not in ("ls", "find", "echo", "printf") else []:
        folder, _, glob = word.rpartition("/")
        if not re.search(r"[*?\[]", glob) or not glob.startswith(".e" if name in SEARCH else ".") or re.search(r"[$`\s]", word):
            continue
        here = resolve(folder or ".")
        names = [x.name for x in here.iterdir()] if here.is_dir() else [".env", ".env.local"]
        if hit := next((n for n in names if is_name(n) and fits(glob, n)), None):
            return f"{word} 會展開到 {hit}"
    if reads_everything(name, args, text):
        words = [a for a in args if not a.startswith("-")]
        words = words[:-1] if name in ("cp", "scp", "rsync") and len(words) > 1 else words
        if any(re.search(r"[$`]", w) and not resolve(w).exists() for w in words):
            return f"{name} 的目錄是變數，看不出底下有沒有 .env"
        known = [x for x in map(resolve, words) if x.exists()]
        for folder in [x for x in known if x.is_dir()] or ([] if known else [resolve(".")]):
            if not folder.is_dir():
                return f"看不出 {name} 在哪個目錄執行"
            try:
                found = under(folder)
            except ValueError:
                return f"{folder} 的檔太多，看不出底下有沒有 .env；改小範圍或用 git grep"
            if found:
                return f"{name} 會讀到 {folder} 底下的 {os.path.relpath(found[0], folder)}；用 git grep，或只給要的檔"
    return ""
