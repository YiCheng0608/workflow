"""本人直接授權：正式刪除、外部帳戶、付費、對外操作。

只能由使用者在自己的互動終端機輸入；代理轉述、留言連結都不算。每筆限一個動作、一個對象、
有期限、用一次。hook 擋代理執行 grant。這是防誤做，不是防偽造：能寫資料目錄的程序也能偽造這個檔。"""

from __future__ import annotations

import sys

from .util import OK, REFUSED, USAGE, DevflowError, append_lines, epoch, iso, locked, read_lines

FILE = "authorizations.jsonl"


def _kind(p, action: str) -> None:
    if action not in p["authorization"]["actions"]:
        raise DevflowError(f"動作只收 {'、'.join(p['authorization']['actions'])}：{action}", USAGE)


def valid(p, logs, action: str, target: str, now: float) -> dict | None:
    rows, bad = read_lines(logs / FILE)
    if bad:
        raise DevflowError(f"{logs / FILE} 第 {bad[0]} 列讀不懂，當作沒有授權")
    used = {r["id"] for r in rows if r.get("type") == "use"}
    return next((r for r in rows if r.get("type") == "grant" and r["id"] not in used and r["action"] == action
                 and r["target"] == target and epoch(r["at"]) <= now < epoch(r["until"])), None)


def use(p, logs, action: str, target: str, now: float, what: str) -> None:
    """取用一筆授權；沒有就拒絕。"""
    with locked(logs, "authorize"):
        row = valid(p, logs, action, target, now)
        if row is None:
            raise DevflowError(f"{action}「{target}」沒有本人直接授權。請使用者在自己的終端機跑："
                               f"devflow.py authorize grant --action {action} --target '{target}'")
        append_lines(logs / FILE, [{"type": "use", "id": row["id"], "at": iso(now), "what": what}])


def cmd_grant(args) -> int:
    p = args.p()
    _kind(p, args.action)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise DevflowError("要由使用者本人在互動終端機執行；代理轉述無效")
    minutes = p["authorization"]["valid_minutes"]
    print(f"授權 {args.action}\n對象：{args.target}\n期限：{minutes} 分鐘，用一次")
    if input("同意就照抄對象再按 Enter：").strip() != args.target:
        raise DevflowError("輸入和對象不同，沒有授權")
    logs = p.claim()
    with locked(logs, "authorize"):
        n = sum(r.get("type") == "grant" for r in read_lines(logs / FILE)[0]) + 1
        append_lines(logs / FILE, [{"type": "grant", "id": f"a{n}", "action": args.action, "target": args.target,
                                    "at": iso(args.now), "until": iso(args.now + minutes * 60)}])
    print(f"a{n} 已授權")
    return OK


def cmd_use(args) -> int:
    p = args.p()
    _kind(p, args.action)
    use(p, p.claim(), args.action, args.target, args.now, args.what)
    print("授權有效，已用掉")
    return OK


def register(sub) -> None:
    c = sub.add_parser("authorize", help="本人直接授權：正式刪除、外部帳戶、付費、對外操作")
    s = c.add_subparsers(dest="sub", required=True)
    g = s.add_parser("grant", help="使用者本人在終端機執行")
    u = s.add_parser("use", help="動作前取用；沒有授權就拒絕")
    for x in (g, u):
        x.add_argument("--action", required=True)
        x.add_argument("--target", required=True, help="路徑、帳戶、金額或操作對象")
    g.set_defaults(run=cmd_grant)
    u.add_argument("--what", default="", help="拿來做什麼")
    u.set_defaults(run=cmd_use)
