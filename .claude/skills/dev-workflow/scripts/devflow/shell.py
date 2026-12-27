"""把 shell 命令拆成一段段的字，給 hook 判斷。讀得懂引號、換行、; & | ( )、$(…)、反引號、heredoc、
bash -c、env 與 sudo 這類前綴；變數不展開。"""

from __future__ import annotations

import re

WRAPPERS = {"sudo", "command", "exec", "time", "nohup", "env", "builtin", "nice", "xargs", "then", "do", "else", "!", "{", "if", "while"}
SHELLS = {"bash", "sh", "zsh", "dash"}
_HEREDOC = re.compile(r"<<-?\s*(?:'([^'\n]+)'|\"([^\"\n]+)\"|\\?([\w.-]+))")


class Unreadable(Exception):
    pass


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


def split(text: str) -> list[list[str]]:
    segments, inner = [[]], []
    word, quote, i = None, "", 0
    text = strip_heredocs(text).replace("\\\n", "")

    def end():
        nonlocal word
        if word is not None:
            segments[-1].append(word)
            word = None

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
        elif ch in "\n;&|()":
            if ch == "&" and (text[i - 1:i] in ("<", ">") or text[i + 1:i + 2] == ">"):  # 2>&1、&>
                word = (word or "") + ch
            else:
                end()
                segments.append([])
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
    out = []
    for seg in segments:
        words = unwrap(seg)
        if not words:
            continue
        name = words[0].rsplit("/", 1)[-1]
        if name in SHELLS or name == "eval":
            code = " ".join(words[1:]) if name == "eval" else next((words[k + 1] for k, w in enumerate(words[:-1]) if re.fullmatch(r"-[a-z]*c", w)), None)
            if code is not None:
                out += split(code)
        out.append([name, *words[1:]])
    for code in inner:
        out += split(code)
    return out


def unwrap(words: list[str]) -> list[str]:
    """拿掉前面的變數指定與 sudo、env、xargs 這類前綴。"""
    words, wrapped = list(words), False
    while words:
        if re.match(r"[A-Za-z_]\w*\+?=", words[0]):
            words.pop(0)
        elif words[0].rsplit("/", 1)[-1] in WRAPPERS:
            words.pop(0)
            wrapped = True
        elif wrapped and words[0].startswith("-"):
            # env -u X、sudo -u X、xargs -n 1 這類選項後面接一個值
            words = words[2:] if words[0] in ("-u", "-n", "-I", "-L", "-P", "-g", "-C", "-S", "--unset", "--chdir") else words[1:]
        else:
            break
    return words
