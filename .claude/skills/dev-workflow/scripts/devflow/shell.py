"""把 shell 命令拆成一段段的字，給 hook 判斷。讀得懂引號、換行、; & | ( )、$(…)、反引號、heredoc、
bash -c、env 與 sudo 這類前綴；變數不展開。重新導向另外記在 Command.redirects，不混進參數。"""

from __future__ import annotations

import re

# 前綴 → 後面要接值的短選項
WRAPPERS = {"sudo": "ughpCTUrtDR", "doas": "uC", "env": "uC", "xargs": "nILPsEdaJRS", "nice": "n", "exec": "a", "time": "fo",
            "timeout": "ks", "gtimeout": "ks", "stdbuf": "ioe", "ionice": "cnpPu", "chrt": "TPD", "taskset": "", "caffeinate": "tw",
            "flock": "wE", "setsid": "", "nohup": "", "command": "", "builtin": "", "busybox": "", "arch": "",
            "then": "", "do": "", "else": "", "elif": "", "!": "", "{": "", "if": "", "while": "", "until": "", "coproc": ""}
LONG_VALUES = {"--signal", "--kill-after", "--unset", "--chdir", "--user", "--group", "--adjustment", "--max-args", "--max-procs",
               "--max-lines", "--delimiter", "--arg-file", "--input", "--output", "--error", "--format", "--class", "--classdata", "--wait", "--timeout"}
FIRST_ARGUMENT = {"timeout", "gtimeout", "chrt", "taskset", "flock"}  # 命令前面還有一個自己的參數：秒數、優先序、鎖檔
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
# 接在不認得的前綴後面（watch git push、find -exec rm）也要看的命令；前面是只印字或搜尋的命令時不算
CARRIED = {"git", "gh", "docker", "docker-compose", "orca", "rm", "rmdir", "mv", "unlink", *SHELLS, "eval"}
MENTIONS = {"echo", "printf", "grep", "egrep", "fgrep", "rg", "ag", "sed", "awk", "jq", "cat", "ls", "head", "tail", "less", "wc", "which", "type", "whereis",
            "man", "info", "help", "test", "[", "[[", "case", "for", "select", "read", "export", "local", "declare", "alias", "cd", "pushd", "mkdir", "touch"}
_REDIRECT = re.compile(r"<<<|<<-?|<>|<&|<|>>|>\||>&|>")
_HEREDOC = re.compile(r"<<-?\s*(?:'([^'\n]+)'|\"([^\"\n]+)\"|\\?([\w.-]+))")


class Unreadable(Exception):
    pass


class Command(list):
    """一段命令的字；[0] 是去掉路徑的命令名稱，只有重新導向時是空字串。"""

    def __init__(self, words=(), redirects=()):
        super().__init__(words)
        self.redirects: list[tuple[str, str]] = list(redirects)


def strip_heredocs(text: str) -> str:
    """拿掉 heredoc 的內文；分隔字沒加引號的內文會被展開，裡面的 $(…) 留著。"""
    out, waiting = [], []
    for row in text.split("\n"):
        if waiting:
            mark, live = waiting[0]
            if row.strip() == mark:
                waiting.pop(0)
            elif live is None:  # 餵給 shell 執行的內文就是命令
                out.append(row)
            elif live:
                out += [f"$({x})" for x in re.findall(r"\$\(([^()]*)\)|`([^`]*)`", row) for x in x if x]
            continue
        out.append(row)
        runs = re.search(rf"(?:^|[\s;&|(/])(?:{'|'.join(SHELLS)})\s[^;&|]*<<", row)
        waiting += [(m[1] or m[2] or m[3], None if runs else bool(m[3]) and "\\" not in m[0]) for m in _HEREDOC.finditer(row.replace("<<<", "   "))]
    return "\n".join(out)


def _closing(text: str, i: int) -> int:
    """「$(」之後的 i 開始，找配對的「)」。"""
    depth, quote = 1, ""
    while i < len(text):
        ch = text[i]
        if ch == "\\" and quote != "'":
            i += 1
        elif quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in "()":
            depth += 1 if ch == "(" else -1
            if not depth:
                return i
        i += 1
    raise Unreadable("$( 沒有收尾")


def split(text: str) -> list[Command]:
    segments, inner = [Command()], []
    word, quote, i, into = None, "", 0, ""
    text = strip_heredocs(text).replace("\\\n", "")

    def end():
        nonlocal word, into
        if word is None:
            return
        if not into:
            segments[-1].append(word)
        elif not into.startswith("<<") or into == "<<<":
            if not (into.endswith("&") and re.fullmatch(r"\d+-?|-", word)):  # 2>&1 不是檔
                segments[-1].redirects.append((into, word))
        word, into = None, ""

    while i < len(text):
        ch = text[i]
        if quote == "'":
            if ch == "'":
                quote = ""
            else:
                word += ch
        elif ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            word = (word or "") + (nxt if not quote or nxt in '"\\$`' else ch + nxt)
            i += 1
        elif ch == "$" and text[i + 1:i + 2] == "(" :
            j = _closing(text, i + 2)
            inner.append(text[i + 2:j])
            word, i = (word or "") + text[i:j + 1], j
        elif ch == "`":
            j = text.find("`", i + 1)
            if j < 0:
                raise Unreadable("反引號沒有收尾")
            inner.append(text[i + 1:j])
            word, i = (word or "") + text[i:j + 1], j
        elif ch == '"':
            quote, word = ("" if quote else '"'), word or ""
        elif quote:
            word += ch
        elif ch == "'":
            quote, word = "'", word or ""
        elif ch in " \t\r":
            end()
        elif ch in "<>":
            if word is not None and re.fullmatch(r"\d+|\{\w+\}", word) and not into:  # 2> 的 2
                word = None
            end()
            into = _REDIRECT.match(text, i)[0]
            i += len(into)
            continue
        elif ch == "&" and text[i + 1:i + 2] == ">":  # &> 檔
            end()
        elif ch in "\n;&|()":
            end()
            into = ""  # <(…)：括號裡的當成另一段命令
            segments.append(Command())
        elif ch == "#" and word is None:
            i = text.find("\n", i)
            if i < 0:
                break
            continue
        else:
            word = (word or "") + ch
        i += 1
    if quote:
        raise Unreadable("引號沒有收尾")
    end()
    out = [c for seg in segments for c in _expand(seg, seg.redirects)]
    for code in inner:
        out += split(code)
    return out


def assigned(text: str) -> dict[str, str]:
    """這段命令裡明寫的 NAME=值；同一個名稱給過不同的值就不採；X=1 命令 $X 的 $X 是舊值，也不採。"""
    found: dict[str, set[str]] = {}
    known: dict[str, str] = {}
    for m in re.finditer(r"(?:^|[\s;&|(])([A-Za-z_]\w*)=(\"[^\"`]*\"|'[^']*'|[^\s;&|()`'\"]*)(?=(?:[ \t]+[A-Za-z_]\w*=\S*)*[ \t]*(?:$|[\n;&|)]))", text):
        value = m[2].strip("'\"")
        value = value if m[2].startswith("'") else fill(value, known)
        found.setdefault(m[1], set()).add(value)
        known[m[1]] = value
    return {k: next(iter(v)) for k, v in found.items() if len(v) == 1 and "$" not in next(iter(v)).removeprefix("$HOME")}


def fill(word: str, known: dict[str, str]) -> str:
    return re.sub(r"\$(?:\{(\w+)\}|(\w+))", lambda m: known.get(m[1] or m[2], m[0]), word)


def base(word: str) -> str:
    return word.rsplit("/", 1)[-1].removesuffix(".exe")


def _expand(words: list[str], redirects=()) -> list[Command]:
    """這一段，加上它再執行的命令。"""
    words, out = unwrap(words), []
    if not words:
        return [Command([""], redirects)] if redirects else []
    name = base(words[0])
    if name in SHELLS or name == "eval":
        code = " ".join(words[1:]) if name == "eval" else next((words[k + 1] for k, w in enumerate(words[:-1]) if re.fullmatch(r"-[a-z]*c", w)), None)
        for part in [code] if code is not None else [x for op, x in redirects if op == "<<<"]:
            out += split(part)
    elif name not in MENTIONS and name not in CARRIED:
        k = next((k for k, w in enumerate(words) if k and base(w) in CARRIED), None)
        if k:
            out += _expand(words[k:])
    return [*out, Command([name, *words[1:]], redirects)]


def unwrap(words: list[str]) -> list[str]:
    """拿掉前面的變數指定與 sudo、env、timeout 這類前綴。"""
    words, wrapper = list(words), ""
    while words:
        w = words[0]
        if re.match(r"[A-Za-z_]\w*\+?=", w):
            words.pop(0)
        elif base(w) in WRAPPERS:
            wrapper = base(words.pop(0))
            left = wrapper in FIRST_ARGUMENT
        elif wrapper == "env" and re.match(r"-S|--split-string", w):  # env -S "git push"：值就是命令
            value = w[2:] if w.startswith("-S") else w.partition("=")[2]
            words = [*(value or " ".join(words[1:2])).split(), *words[1 if value else 2:]]
        elif wrapper and w.startswith("-") and w != "-":
            value = w in LONG_VALUES or len(w) == 2 and w[1] in WRAPPERS[wrapper]
            words = words[2 if value else 1:]
        elif wrapper and left:
            words.pop(0)
            left = False
        else:
            break
    return words
