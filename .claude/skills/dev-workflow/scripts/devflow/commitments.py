"""統籌承諾：答應日後做的事落在 logs/commitments.jsonl，換手、重開都不會丟。

一列一個 JSON，只增不改：
  {"type": "add", "id", "issue", "due"（UTC 或 null）, "text", "url", "at", "session_id",
   "after"?, "needs"?, "wait_reason"?, "replaces"?}
  {"type": "done", "id", "at", "session_id", "url"}
add 擋下排不進去的承諾，一次列出全部原因；只看欄位，不讀文字裡的順序。"""

from __future__ import annotations

import re
from datetime import datetime

from . import coordinator, snapshot, talk
from .util import OK, REFUSED, SETUP, USAGE, DevflowError, append_lines, by_hand, epoch, iso, one_line, read_lines, remind

FILE = "commitments.jsonl"
SOON = 24 * 3600
SLOT = 4 * 3600  # 兩個到期差不到這麼多就算同一時段
WAIT_REASONS = {"hardware": "硬體", "source": "來源還沒公布", "forward": "前瞻紀錄"}
ID = re.compile(r"c[1-9]\d*")
DISK = re.compile(r"disk:[1-9]\d*")


class Book:
    def __init__(self, rows: list[dict]):
        self.added = {r["id"]: r for r in rows if r.get("type") == "add"}
        self.kept = {r["id"] for r in rows if r.get("type") == "done"}
        self.replaced = {old: r["id"] for r in self.added.values() for old in r.get("replaces", [])}
        self.open = [r for i, r in self.added.items() if i not in self.kept and i not in self.replaced]

    def current(self, cid: str) -> str:
        while cid in self.replaced:
            cid = self.replaced[cid]
        return cid

    def next_id(self) -> str:
        return f"c{max((int(i[1:]) for i in self.added), default=0) + 1}"

    def holds(self, ref: str, closed: set[int] | None) -> bool | None:
        """這個 --after 成立了嗎；None 是查不到。"""
        if ref.startswith("c"):
            return self.current(ref) in self.kept
        return None if closed is None else int(ref[1:]) in closed


def load(logs) -> Book:
    rows, bad = read_lines(logs / FILE)
    ok = all(r.get("type") in ("add", "done") and ID.fullmatch(str(r.get("id"))) for r in rows)
    ok = ok and all(isinstance(r.get("issue"), int) and isinstance(r.get("text"), str) for r in rows if r["type"] == "add")
    if bad or not ok:
        raise DevflowError(f"{logs / FILE} 有讀不懂的列{f'（第 {bad[0]} 列）' if bad else ''}；修好前不寫入、不判定", SETUP)
    return Book(rows)


def unrecorded(p, snap, book: Book) -> tuple[list[str], list[str]]:
    """(有留言但沒進承諾檔的, 未查完的原因)。"""
    known = {r.get("url") for r in book.added.values()}
    missing, notes = [], []
    for key in ("issues", "prs"):
        if not snap.complete(key):
            notes.append(f"未查完：open {key}，不能確認承諾都已登記")
        for t in snap.rows(key):
            if not t["comments_complete"]:
                notes.append(f"未查完：#{t['number']} 的留言")
            missing += [c["url"] for c in t["comments"]
                        if talk.is_type(p, c.get("body"), "promise") and talk.official(p, c) and c.get("url") not in known]
    return missing, list(dict.fromkeys(notes))


def closed_numbers(snap) -> set[int] | None:
    """關閉的單號看不到全部，所以回傳「不在 open 清單」的判斷器；沒查完就是 None。"""
    if not (snap.complete("issues") and snap.complete("prs")):
        return None
    opened = {t["number"] for k in ("issues", "prs") for t in snap.rows(k)}

    class Closed(set):
        def __contains__(self, n):
            return n not in opened
    return Closed()


def local(p, at: float) -> datetime:
    return datetime.fromtimestamp(at, p.tz)


def window_of(when: datetime, windows: list) -> list | None:
    return next((w for w in windows if w[0] <= f"{when:%H:%M}" < w[1]), None)


def weekday_word(p, text: str) -> str | None:
    words = sorted(p["environment"]["weekday_only_words"], key=len, reverse=True)
    text = text.replace("_", "-")
    return next((w for w in words if re.search(rf"(?<![A-Za-z0-9]){re.escape(w)}(?![A-Za-z0-9])" if w.isascii() else re.escape(w), text, re.I)), None)


def _reach(draft: dict, rest: list[dict], book: Book) -> dict[str, set[str]]:
    """每個節點等到誰（含間接）。節點是承諾 id；等一張單也就是等那張單的未兌現承諾。"""
    nodes = {draft["id"]: draft, **{c["id"]: c for c in rest}}

    def direct(c: dict) -> set[str]:
        out = set()
        for ref in c.get("after", []):
            if ref.startswith("c"):
                cid = book.current(ref)
                out.add(draft["id"] if cid in draft.get("replaces", []) else cid)
            else:  # 等本單自己關閉不算繞圈
                out |= {i for i, o in nodes.items() if o["issue"] == int(ref[1:]) and ref not in o.get("after", [])}
        return out & set(nodes)

    edges = {i: direct(c) for i, c in nodes.items()}
    reach = {}
    for i in nodes:
        seen, todo = set(), list(edges[i])
        while todo:
            n = todo.pop()
            if n not in seen:
                seen.add(n)
                todo += edges[n]
        reach[i] = seen
    return reach


def problems(p, draft: dict, book: Book, now: float, weekend_ok: bool) -> list[str]:
    out = []
    for cid in draft["replaces"]:
        if cid not in {c["id"] for c in book.open}:
            out.append(f"--replaces {cid}：不是未兌現的承諾")
    rest = [c for c in book.open if c["id"] not in draft["replaces"]]
    for c in rest:
        if c["issue"] == draft["issue"]:
            out.append(f"#{draft['issue']} 已有未兌現的 {c['id']}，一張單最多一則；用 --replaces {c['id']}，"
                       f"還沒做的事抄進 --text：{one_line(c['text'])}")
    for ref in draft["after"]:
        if ref.startswith("c") and ref not in book.added:
            out.append(f"--after {ref}：沒有這則承諾")
        elif ref.startswith("c") and book.current(ref) in book.kept:
            out.append(f"--after {ref}：已兌現，不必等")
    reach = _reach(draft, rest, book)
    if draft["id"] in reach[draft["id"]]:
        out.append("--after 繞成一圈，或和現有的先後順序相反")
    needs = set(draft["needs"])
    resources = p["environment"]["exclusive_resources"]
    if unknown := [n for n in needs if n not in resources and not DISK.fullmatch(n)]:
        out.append(f"--needs 只收 {'、'.join(k for k in resources if k != '$free') or '（environment.exclusive_resources 沒設）'}、disk:<GB>：{'、'.join(unknown)}")
    if draft["due"]:
        due = epoch(draft["due"])
        when = local(p, due)
        if w := window_of(when, p["environment"]["commitment_avoid_windows"]):
            out.append(f"--due {when:%m-%d %H:%M} 落在要避開的時段 {w[0]}～{w[1]}，改到 {w[1]} 以後")
        if when.weekday() >= 5 and not weekend_ok and (word := weekday_word(p, draft["text"])):
            out.append(f"--due 是週末，內容提到只在週間跑的「{word}」；改到週一，確定要就加 --weekend-ok")
        for c in rest:
            if not c.get("due"):
                continue
            other = epoch(c["due"])
            before, behind = c["id"] in reach[draft["id"]], draft["id"] in reach[c["id"]]
            if before and other > due:
                out.append(f"--due 比它要等的 {c['id']}（{c['due']}）還早")
            if behind and now < other < due:
                out.append(f"--due 比等它的 {c['id']}（{c['due']}）還晚，先把那則往後移")
            if before or behind or abs(max(other, now) - max(due, now)) >= SLOT:
                continue
            theirs = set(c.get("needs", []))
            clash = {n for n in needs & theirs if n in resources}
            clash |= {n for n in needs if set(resources.get(n, {}).get("conflicts", [])) & theirs}
            clash |= {n for n in theirs if set(resources.get(n, {}).get("conflicts", [])) & needs}
            if clash:
                out.append(f"前後 4 小時內 {c['id']} 也要獨占{'、'.join(resources[n]['label'] for n in sorted(clash))}；"
                           f"用 --after {c['id']} 排在後面或改時段")
    late = draft["due"] and epoch(draft["due"]) - now > SOON
    if (late or (not draft["due"] and not draft["after"])) and not draft.get("wait_reason"):
        why = "到期在 24 小時以後" if late else "沒有到期也沒有 --after"
        out.append(f"{why}：不能現在做的理由只有 "
                   + "、".join(f"{k}（{v}）" for k, v in WAIT_REASONS.items()) + "，寫 --wait-reason；都不是就現在做")
    return out


def _refs(text: str, pattern: str, flag: str) -> list[str]:
    values = [v for v in re.split(r"[,，、\s]+", text or "") if v]
    for v in values:
        if not re.fullmatch(pattern, v):
            raise DevflowError(f"{flag} 的值不對：{v}", USAGE)
    return list(dict.fromkeys(values))


def line(p, c: dict, tag: str = "") -> str:
    due = f"{local(p, epoch(c['due'])):%Y-%m-%d %H:%M}" if c.get("due") else "無到期時間"
    extra = "；".join(filter(None, ["等 " + "、".join(c["after"]) if c.get("after") else "",
                                     "要 " + "、".join(c["needs"]) if c.get("needs") else "",
                                     f"等待理由 {c['wait_reason']}" if c.get("wait_reason") else ""]))
    return f"{tag}[{c['id']}] {due} #{c['issue']} {one_line(c['text'], 120)}" + (f"〔{extra}〕" if extra else "")


def listing(p, book: Book, now: float, closed: set[int] | None = None, due_only: bool = False) -> list[str]:
    out, rest, unknown = [], 0, 0
    for c in sorted(book.open, key=lambda c: (c.get("due") is None, c.get("due") or "")):
        at = epoch(c.get("due"))
        holds = [book.holds(r, closed) for r in c.get("after", [])]
        if at is not None and at <= now:
            tag = "已到期 "
        elif holds and all(holds):
            tag = "條件成立 "
        elif at is not None and at - now <= SOON:
            tag = "24 小時內 "
        else:
            tag = ""
        unknown += None in holds
        if due_only and not tag:
            rest += 1
            continue
        out.append(line(p, c, tag))
    if rest:
        out.append(f"其他 {rest} 則還沒到" + (f"（{unknown} 則的 --after 未查完）" if unknown else ""))
    return out


_NAMED = re.compile(r"AC-(\d+)(?!\d)(?:[ \t]*[~～][ \t]*(?:(AC-)(\d+)(?!\d)|(\d+)(?![\d/:]|[-.]\d)))?")


def names_ac(text: str, number: int, last: int) -> bool:
    """文字提到 AC-n，或範圍 AC-1～3、AC-1～AC-3 涵蓋它。和 stock-lab 的 named_ac 相同：寫反的只算寫明 AC- 的那端；
    沒寫 AC- 的尾端是日期、時間，或超過本文最後一條 last，就不是範圍。"""
    for first, prefix, written, bare in _NAMED.findall(text):
        a = int(first)
        b = int(written or bare or first)
        if bare and b > last:
            b = a
        if a <= number <= b or number == a or (prefix and number == b):
            return True
    return False


def cmd_add(args) -> int:
    p = args.p()
    issue = talk.comment_url(p, args.url)
    if args.due == "none":
        due = None
    else:
        at = epoch(args.due)
        if at is None:
            raise DevflowError(f"--due 要是帶時區的時間（2026-01-02T09:00+08:00）或 none：{args.due}", USAGE)
        due = iso(at)
    if not args.text.strip():
        raise DevflowError("--text 不能是空的", USAGE)
    after = [r if r[0] in "#c" else f"#{r}" for r in _refs(args.after, r"#?[1-9]\d*|c[1-9]\d*", "--after")]
    with coordinator.acting(p, args) as (logs, me):
        book = load(logs)
        draft = {"type": "add", "id": book.next_id(), "issue": issue, "due": due, "text": args.text.strip(),
                 "url": args.url, "at": iso(args.now), "session_id": me, "after": after,
                 "needs": _refs(args.needs, r"[a-z0-9:_-]+", "--needs"),
                 "replaces": _refs(args.replaces, r"c[1-9]\d*", "--replaces")}
        if args.wait_reason:
            draft["wait_reason"] = args.wait_reason
        # 留言先存在，承諾才算有出處；快照裡看得到那則就核對它的類型
        thread = snapshot.load(p, args.now).thread(issue)
        why = problems(p, draft, book, args.now, args.weekend_ok)
        notes = by_hand(p, why, [f"--url 指的留言不是{p.text('promise')}" for c in (thread or {}).get("comments", [])
                                 if c.get("url") == args.url and not talk.is_type(p, c.get("body"), "promise")])
        if any(c.get("url") == args.url and talk.trusted(p, c) is False for c in (thread or {}).get("comments", [])):
            why.append("--url 指的留言是外人寫的，不能當承諾的出處")
        if why:
            raise DevflowError("未寫入：\n- " + "\n- ".join(why), USAGE)
        append_lines(logs / FILE, [{k: v for k, v in draft.items() if v != []}])
        again = load(logs)
        if draft["id"] not in again.added:
            raise DevflowError("寫入後讀不回這則承諾", SETUP)
    print(draft["id"])
    remind(notes)
    for old in draft["replaces"]:
        print(f"已取代：{line(p, book.added[old])}")
    return OK


def cmd_done(args) -> int:
    p = args.p()
    talk.comment_url(p, args.url)
    with coordinator.acting(p, args) as (logs, me):
        book = load(logs)
        if args.id not in book.added:
            raise DevflowError(f"沒有這則承諾：{args.id}")
        if args.id in book.kept:
            print(f"{args.id} 早已兌現")
            return OK
        if args.id in book.replaced:
            raise DevflowError(f"{args.id} 已被 {book.current(args.id)} 取代")
        append_lines(logs / FILE, [{"type": "done", "id": args.id, "at": iso(args.now), "session_id": me, "url": args.url}])
    print(f"{args.id} 已兌現")
    return OK


def cmd_list(args) -> int:
    p = args.p()
    book = load(p.logs)
    late = sum(1 for c in book.open if c.get("due") and epoch(c["due"]) <= args.now)
    print(f"未兌現的承諾：{len(book.open)} 則（已到期 {late} 則）")
    for text in listing(p, book, args.now, closed_numbers(snapshot.load(p, args.now))):
        print(text)
    return OK


def register(sub) -> None:
    c = sub.add_parser("commit", help="統籌承諾：登記、兌現、列出")
    s = c.add_subparsers(dest="sub", required=True)
    a = s.add_parser("add", help="登記一則承諾")
    a.add_argument("--due", required=True, help="帶時區的時間，或 none")
    a.add_argument("--url", required=True, help="Issue 上那則承諾留言的連結")
    a.add_argument("--text", required=True)
    a.add_argument("--after", default="", help="等哪些單關閉或承諾兌現：12,c3")
    a.add_argument("--needs", default="", help="執行時獨占什麼")
    a.add_argument("--replaces", default="", help="取代哪幾則：c3")
    a.add_argument("--wait-reason", choices=tuple(WAIT_REASONS))
    a.add_argument("--weekend-ok", action="store_true")
    a.add_argument("--session")
    a.set_defaults(run=cmd_add)
    d = s.add_parser("done", help="兌現")
    d.add_argument("id")
    d.add_argument("--url", required=True, help="寫明已兌現的留言連結")
    d.add_argument("--session")
    d.set_defaults(run=cmd_done)
    s.add_parser("list", help="列出未兌現的").set_defaults(run=cmd_list)
