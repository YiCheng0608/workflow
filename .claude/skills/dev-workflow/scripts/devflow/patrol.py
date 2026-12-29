"""巡邏：一次印出該處理的事。離開碼的先後照 stock-lab：換手 10、名額 11、決策漏同步 12、研究單 13。"""

from __future__ import annotations

import re

from . import commitments, coordinator, events, overview, research, slots, snapshot, talk
from .util import HANDOFF, OK, RESEARCH, SETUP, UNSYNCED, USAGE, VACANCY, DevflowError, first_line, one_line


def unsynced(p, snap) -> tuple[list[str], list[str]]:
    """治理單上該寫進本文卻沒寫的決定。"""
    number = p["governance_issue"]
    if not number:
        return [], []
    t = snap.thread(number)
    if t is None:
        return [], [f"未查完：治理單 #{number} 不在快照"]
    notes = [] if t["comments_complete"] else [f"未查完：治理單 #{number} 的留言"]
    body = t.get("body") or ""
    ids = set(re.findall(r"(?<!\d)(\d{6,})(?!\d)", body)) | set(talk.LINK.findall(body))
    archive = [l for l in body.splitlines() if l.strip().startswith(p.text("archive"))]
    marks = talk.LINK.findall(archive[0]) if len(archive) == 1 else []
    if archive and len(marks) != 1:
        return [], notes + [f"未查完：治理單本文的「{p.text('archive')}」要剛好一行、一個留言連結"]
    upto = int(marks[0]) if marks else 0
    covered, rows = set(), []
    for c in t["comments"]:
        text = c.get("body") or ""
        m = talk.LINK.search(c.get("url") or "")
        if not m:
            continue
        if talk.trusted(p, c) is False:  # 外人在治理單說的不是使用者的決定
            continue
        off = any(l.strip().startswith(p.text("not_synced")) for l in text.splitlines())
        if m[1] in ids or int(m[1]) <= upto or (off and talk.official(p, c)):
            covered |= {m[1], *talk.LINK.findall(text)}
            continue
        decision = talk.is_type(p, text, "decision") or talk.is_type(p, text, "promise")
        if decision or not talk.marked(p, text) and not talk.is_type(p, text, "report"):
            rows.append((m[1], c))
    return [f"#{number} 漏同步：{one_line(first_line(c['body']), 60)} {c['url']}" for i, c in rows if i not in covered], notes


def cmd_patrol(args) -> int:
    p = args.p()
    if args.closed and not args.overview:
        raise DevflowError("--closed 要和 --overview 一起用", USAGE)
    with coordinator.acting(p, args) as (logs, me):
        old = coordinator.heartbeat(logs)
        coordinator.beat(logs, me, args.terminal or old.get("terminal_handle", ""), args.now)
    snap = snapshot.load(p, args.now)
    book = commitments.load(logs)
    q = events.Queue(logs)
    asked, promised, late = ([], []), ([], []), ([], [])
    if not snap.problem:
        asked, promised, late = talk.unanswered(p, snap), commitments.unrecorded(p, snap, book), unsynced(p, snap)
    missing_text = late[0]
    r = slots.report(p, snap, args.now)
    if args.overview:
        for text in overview.page(p, snap, r, book, q, logs, args.now, asked, promised, late, args.closed):
            print(text)
        print("## 巡邏")
    else:
        if snap.problem:
            print(f"未查完：{snap.problem}")
        print(f"未處理的事件 {len(q.pending())} 個；游標 {q.cursor()}")
        for item in asked[0]:
            print(f"未回覆的提問 #{item['number']} {item['url']}")
        for url in promised[0]:
            print(f"承諾沒登記：{url}")
        for text in missing_text + list(dict.fromkeys(asked[1] + promised[1] + late[1])):
            print(text)
        for text in slots.lines(p, r):
            print(text)
        for text in commitments.listing(p, book, args.now, commitments.closed_numbers(snap), due_only=True):
            print(text)
    hold = slots.quiet(p, args.now)
    held = f"（{hold[0]}～{hold[1]} 不派新工，只提示）" if hold else ""
    code = SETUP if snap.problem else OK
    if r.free and r.ready:
        print(f"名額空缺 {r.free} 個，請派工：#{r.ready[0][0]}{held}")
        code = code if hold else VACANCY
    if missing_text and code == OK:
        code = UNSYNCED
    rs = p["research"]
    if rs["enabled"] and r.free and not r.ready and not r.notes and r.research_open is not None and r.research_open < rs["max_open"]:
        valid = research.no_topic_valid(p, logs, snap, args.now)
        print(f"研究單 {r.research_open}／{rs['max_open']} 張，名額空 {r.free} 個，待辦沒有可派的單：照 references/research.md 開研究單{held}"
              + (f"；已查過，下次每日提醒：{valid}" if valid else ""))
        if code == OK and not hold:
            code = RESEARCH
    compactions, context, seen = coordinator.measured(p, logs, me, args.compactions, args.context)
    for text in seen:
        print(text)
    reasons = coordinator.handoff_reasons(p, compactions, context)
    if reasons:
        print("已達換手條件：" + "、".join(reasons))
        code = HANDOFF
    return code


def register(sub) -> None:
    c = sub.add_parser("patrol", help="統籌一輪工作的起點：該處理的事與名額")
    c.add_argument("--session")
    c.add_argument("--terminal", default="")
    c.add_argument("--compactions", type=int, help="主對話壓縮了幾次；預設自己讀")
    c.add_argument("--context", type=int, help="目前 context 的 token 數；預設自己讀")
    c.add_argument("--overview", action="store_true", help="印現況頁：每張單在哪一步、等誰；接手時先讀")
    c.add_argument("--closed", metavar="檔", help="已關的單的清單，和 --overview 一起用；命令由現況頁印出")
    c.set_defaults(run=cmd_patrol)
