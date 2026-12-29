"""Issue／PR 留言：固定前綴、統籌標記、提問與決定互連、先留言後短訊、送出前的畫面檢查。"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

from . import coordinator, slots, snapshot
from .util import OK, REFUSED, SETUP, USAGE, DevflowError, by_hand, epoch, first_line, read_text, remind, write_atomic

KINDS = ("question", "decision", "report", "review", "promise", "first_time")
LINK = re.compile(r"#issuecomment-(\d+)")
TRUSTED = ("OWNER", "MEMBER", "COLLABORATOR")
CHAT = re.compile(r"orca_session_id:[A-Za-z0-9][A-Za-z0-9_-]*")  # Orca Chat 的識別碼；其他寫法都當 terminal handle


def _pattern(prefix: str) -> re.Pattern:
    """設定的前綴；冒號全形半形都認。"""
    return re.compile(r"\s*" + re.escape(prefix).replace("：", "[：:]"))


def is_type(p, body, key: str) -> bool:
    return bool(_pattern(p.text(key)).match((body or "").lstrip("\ufeff")))


def marked(p, body) -> bool:
    lines = (body or "").rstrip().splitlines()
    return bool(lines) and lines[-1].strip() == p["coordinator_mark"]


def trusted(p, c: dict) -> bool | None:
    """這則留言的作者能不能替專案說話。看 GitHub 給的 authorAssociation，不看內文：標記誰都能貼。沒有這個欄位是 None。"""
    who = c.get("authorAssociation")
    if not isinstance(who, str) or not who:
        return None
    logins = [x.lower() for x in p["review"]["trusted_logins"]]
    login = c["author"].get("login") if isinstance(c.get("author"), dict) else None
    return who in TRUSTED and (not logins or str(login or "").lower() in logins)


def official(p, c: dict) -> bool:
    """統籌的留言：作者可信，最後一行是統籌標記。"""
    return trusted(p, c) is True and marked(p, c.get("body"))


def unmark(p, body) -> str:
    return (body or "").rstrip().removesuffix(p["coordinator_mark"]).rstrip() if marked(p, body) else (body or "")


def comment_url(p, url: str) -> int:
    """這個 repo 的留言連結；回傳單號。"""
    m = re.fullmatch(rf"https://github\.com/{re.escape(p['github_repo'])}/(?:issues|pull)/(\d+)#issuecomment-\d+", url or "")
    if not p["github_repo"] or not m:
        raise DevflowError(f"要是 {p['github_repo'] or '<github_repo 未設>'} 的留言連結：{url}", USAGE)
    return int(m[1])


def outbound(p, text: str) -> list[str]:
    """不能送上 GitHub 的內容；只寫行號與樣式序號，不重印內容。"""
    out = []
    for i, pattern in enumerate(p["review"]["outbound_patterns"], 1):
        rx = re.compile(pattern)
        out += [f"第 {n} 行符合 review.outbound_patterns 第 {i} 項" for n, line in enumerate(text.splitlines(), 1) if rx.search(line)]
    return out


def unanswered(p, snap) -> tuple[list[dict], list[str]]:
    """(沒有決定連到的提問, 未查完的原因)。治理單不算。"""
    answered, questions, notes = set(), [], []
    for key, label in (("issues", "Issue"), ("prs", "PR")):
        if not snap.complete(key):
            notes.append(f"未查完：open {label}")
        for t in snap.rows(key):
            if key == "issues" and t["number"] == p["governance_issue"]:
                continue
            if not t["comments_complete"]:
                notes.append(f"未查完：#{t['number']} 的留言")
            for c in t["comments"]:
                body = c.get("body")
                if is_type(p, body, "decision") and trusted(p, c):
                    answered.update(LINK.findall(body))
                elif is_type(p, body, "question"):
                    questions.append({"number": t["number"], "url": c.get("url") or "", "at": c.get("createdAt") or ""})
    left = [q for q in sorted(questions, key=lambda q: q["at"]) if not set(LINK.findall(q["url"])) & answered]
    return left, notes


def is_chat(handle) -> bool:
    return bool(CHAT.fullmatch(handle or ""))


def chat_state(doc, handle: str = "") -> tuple[str, bool]:
    """（Chat 不能送的原因, 是不是正在回合中）。doc 是 orca agent show --json 的輸出；欄位不認得就不能送。"""
    got = doc.get("result") if isinstance(doc, dict) else None
    kind, places = (got.get("kind"), got.get("places")) if isinstance(got, dict) else (None, None)
    if kind == "terminal":
        return "這個識別碼是 terminal 裡的代理，不是 Chat；改登記它的 terminal handle", False
    if kind != "chat" or not isinstance(places, list) or not all(isinstance(x, dict) for x in places):
        return "讀不到 Chat 的狀態：orca 的輸出格式不認得", False
    if handle and f"orca_session_id:{got.get('orcaSessionId')}".lower() != handle.lower():
        return "讀到的是另一個 Chat 的狀態", False
    if not places:
        return "Orca 沒有這個 Chat 的狀態（分頁關了，或還沒有過回合）", False
    # state 把背景工作也算進去；mainAgentState 才是主對話有沒有在回合中，舊版沒有這個欄位
    states = [(x.get("state"), x.get("mainAgentState", x.get("state"))) for x in places]
    if any(s in ("blocked", "waiting") for pair in states for s in pair):
        return "Chat 停在等核可或等回答，只有使用者能處理", False
    if any(s not in ("working", "done") for pair in states for s in pair):
        return "Chat 的狀態不認得", False
    return "", any(main == "working" for _, main in states)


def screen_problem(p, doc) -> str:
    """terminal 畫面能不能送字；"" 才能送。doc 是 orca terminal read --screen --json 的輸出。"""
    t = ((doc or {}).get("result") or {}).get("terminal") or {}
    tail, rows = t.get("tail"), t.get("tailRows") or []
    if t.get("source") != "screen" or not isinstance(tail, list):
        return "讀不到算出來的畫面，無法確認沒有確認框"
    lines: list[str] = []
    for i, text in enumerate(map(str, tail)):
        row = rows[i] if i < len(rows) and isinstance(rows[i], dict) else {}
        if lines and row.get("wrapped") is True:
            before = rows[i - 1] if isinstance(rows[i - 1], dict) else {}
            lines[-1] += " " * int(before.get("trailingSpaces") or 0) + text
        else:
            lines.append(text)
    text = " ".join(" ".join(lines).split())
    if not text:
        return "畫面上沒有字，無法確認沒有確認框"
    for mark in p.text("prompt_marks"):
        if mark in text:
            return f"停在權限或信任確認框（畫面有「{mark}」），只有使用者能選"
    if str(t.get("draft") or "").strip():  # Orca 把輸入框裡的字放在這裡，不在 tail；舊版沒有這個欄位
        return "輸入框有還沒送出的文字，現在送會連它一起送出；先由使用者送出或清掉"
    return ""


def read_problem(p, doc) -> str:
    """只有讀到的檔、不知道是哪一種時用：Chat 的狀態或 terminal 的畫面。"""
    chat = isinstance(doc, dict) and isinstance(doc.get("result"), dict) and "places" in doc["result"]
    return chat_state(doc)[0] if chat else screen_problem(p, doc)


def read_screen(path: str) -> dict:
    try:
        return json.loads(read_text(Path(path), "畫面"))
    except ValueError:
        raise DevflowError(f"畫面檔不是 JSON：{path}", SETUP) from None


def read_command(terminal: str) -> list[str]:
    """送字之前看的東西：terminal 是畫面，Chat 是狀態。"""
    if is_chat(terminal):
        return ["orca", "agent", "show", "--id", terminal, "--json"]
    return ["orca", "terminal", "read", "--terminal", terminal, "--screen", "--json"]


def send_command(terminal: str, text: str) -> list[str]:
    if is_chat(terminal):
        return ["orca", "agent", "send", "--id", terminal, "--text", text, "--json"]
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", terminal or ""):
        raise DevflowError(f"terminal handle 不對：{terminal}", USAGE)
    return ["orca", "terminal", "send", "--terminal", terminal, "--text", text, "--enter", "--wait-submit", "30", "--json"]


def on_orca(p) -> bool:
    return p["dispatch"]["backend"] == "orca"


def delivery(p, terminal: str, text: str) -> str:
    """把一行字送進 terminal 或 Chat 的做法：orca 是命令，其他由人貼上。"""
    if on_orca(p):
        return shlex.join(send_command(terminal, text))
    if is_chat(terminal):
        return f"在 Chat {terminal} 確認沒有等核可或等回答，再貼上：{text}"
    return f"在 terminal {terminal or '（沒有登記）'} 看過畫面、沒有確認框，再貼上：{text}"


def check_screen(p, path: str | None, terminal: str) -> str:
    """送字前的檢查；"" 才能送。orca 一定要給畫面檔，其他 backend 由貼的人看。
    Chat 正在回合中時照送：短訊排在那個回合之後，不打斷。"""
    if not path:
        if on_orca(p):
            raise DevflowError(f"要 --screen-file：{shlex.join(read_command(terminal)) if is_chat(terminal) else 'orca terminal read --screen --json'} 的輸出", USAGE)
        return ""
    doc = read_screen(path)
    return chat_state(doc, terminal)[0] if is_chat(terminal) else screen_problem(p, doc)


def folder_number(p, args) -> int:
    """留言檔放哪張單的暫存目錄：PR 用它分支上的單號，結案才清得到；看不出來就用 PR 號。"""
    if args.where != "pr":
        return args.number
    pr = snapshot.load(p, args.now).thread(args.number) or {}
    for name in (pr.get("headRefName"), slots.git(p, "branch", "--show-current", check=False)):
        if m := re.match(r"task/(\d+)(?:-|$)", name or ""):
            return int(m[1])
    return args.number


def cmd_comment(args) -> int:
    """檢查並產生留言檔；印出要跑的 gh 命令，不自己送。"""
    p = args.p()
    body = read_text(Path(args.body_file), "留言本文").strip()
    kinds = [k for k in KINDS if is_type(p, body, k)]
    soft = []  # stock-lab 的留言類型只靠人守（GUARDRAILS 強制手段「無」）
    if not kinds:
        names = "、".join(p.text(k) for k in KINDS)
        soft.append(f"第一行要以固定前綴開頭：{names}")
    kind = kinds[0] if kinds else ""
    lines = [l for l in body.splitlines()[1:] if l.strip()]
    others = [l for l in lines if any(is_type(p, l, k) for k in ("question", "decision", "review", "promise"))]
    if others:
        soft.append(f"一則留言只放一種類型，另開一則：{others[0][:40]}")
    if args.role == "engineer" and kind in ("decision", "promise"):
        soft.append(f"{p.text(kind)}只由統籌寫")
    if args.role == "coordinator" and kind == "question":
        soft.append("統籌不寫提問；需要使用者的事寫在治理單")
    if kind == "decision" and args.number != p["governance_issue"] and not LINK.search(body) and not args.no_question:
        soft.append("決定要附它回覆的提問留言連結（#issuecomment-<id>）；不是回覆提問的加 --no-question")
    if kind == "review" and not re.search(r"head `[0-9a-f]{7,40}`", first_line(body)):
        soft.append("review 第一行要寫 head `<sha>`")
    problems = outbound(p, body)
    notes = by_hand(p, problems, soft)
    if problems:
        raise DevflowError("留言沒有產生：\n- " + "\n- ".join(problems))
    if args.role == "coordinator":
        with coordinator.acting(p, args):
            body = f"{unmark(p, body)}\n\n{p['coordinator_mark']}"
    elif p["coordinator_mark"] in body:
        raise DevflowError("工程師與獨立 review 的留言不能帶統籌標記")
    out = Path(args.out) if args.out else p.task_root / f"t{folder_number(p, args)}" / "comments" / f"{kind or 'other'}-{int(args.now)}.md"
    write_atomic(out, body)
    remind(notes)
    print(shlex.join(["gh", args.where, "comment", str(args.number), "--repo", p["github_repo"], "--body-file", str(out)]))
    return OK


def cmd_notify(args) -> int:
    """先留言、後短訊：短訊只有留言連結，畫面有確認框就不給命令。"""
    p = args.p()
    with coordinator.acting(p, args):
        comment_url(p, args.url)
        if problem := check_screen(p, args.screen_file, args.terminal):
            raise DevflowError(f"不送：{problem}", REFUSED)
        print(delivery(p, args.terminal, p.text("comment_notice").format(url=args.url)))
    return OK


def cmd_questions(args) -> int:
    p = args.p()
    left, notes = unanswered(p, snapshot.load(p, args.now).need())
    for q in left:
        minutes = int((args.now - (epoch(q["at"]) or args.now)) // 60)
        print(f"未回覆的提問 #{q['number']} {minutes} 分鐘 {q['url']}")
    for n in dict.fromkeys(notes):
        print(n)
    if not left:
        print("沒有未回覆的提問" if not notes else "未查完，不能判定沒有")
    return REFUSED if left or notes else OK


def register(sub) -> None:
    c = sub.add_parser("comment", help="檢查留言並印出送出命令")
    c.add_argument("number", type=int)
    c.add_argument("--where", choices=("issue", "pr"), default="issue")
    c.add_argument("--role", choices=("coordinator", "engineer", "reviewer"), required=True)
    c.add_argument("--body-file", required=True)
    c.add_argument("--out", help="產生的留言檔；預設在任務暫存目錄")
    c.add_argument("--no-question", action="store_true", help="這則決定不是回覆提問")
    c.add_argument("--session")
    c.set_defaults(run=cmd_comment)
    c = sub.add_parser("notify", help="留言後通知 terminal 或 Chat：只傳連結")
    c.add_argument("--url", required=True)
    c.add_argument("--terminal", required=True, help="terminal handle，或 Chat 的 orca_session_id:<id>")
    c.add_argument("--screen-file", help="orca terminal read --screen --json 的輸出，Chat 是 orca agent show --json；backend 是 orca 時必填")
    c.add_argument("--session")
    c.set_defaults(run=cmd_notify)
    sub.add_parser("questions", help="列出還沒有決定連到的提問").set_defaults(run=cmd_questions)
