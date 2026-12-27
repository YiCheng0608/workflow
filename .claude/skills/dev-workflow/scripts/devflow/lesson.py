"""防再犯：第一次留紀錄，第二次要有會失敗的檢查（先紅後綠）才算處理完。"""

from __future__ import annotations

import re
import shlex
import shutil
import tempfile
from pathlib import Path

from . import slots, talk
from .util import OK, REFUSED, USAGE, DevflowError, append_lines, by_hand, iso, locked, read_json, read_lines, remind, run

FILE = "lessons.jsonl"
LAYERS = ("架構", "型別", "lint／CI", "測試", "文件")
SEARCH_LIMIT = 100


def _key(text: str) -> str:
    return " ".join(text.lower().split())


def rows(logs) -> list[dict]:
    found, bad = read_lines(logs / FILE)
    if bad:
        raise DevflowError(f"{logs / FILE} 第 {bad[0]} 列讀不懂")
    return found


def unresolved(logs, number: int | None = None) -> list[dict]:
    """犯了第二次、還沒有紅綠證明也沒有任務單的。"""
    found = rows(logs)
    solved = {_key(r["key"]) for r in found if r["type"] in ("proof", "task")}
    last = {_key(r["key"]): r for r in found if r["type"] == "again"}
    return [r for k, r in last.items() if k not in solved and (number is None or number in r["numbers"])]


def search_command(p, key: str) -> list[str]:
    return ["gh", "search", "issues", p.text("first_time") + key, "--repo", p["github_repo"], "--match", "comments",
            "--include-prs", "--limit", str(SEARCH_LIMIT), "--json", "number,title,url"]


def cmd_record(args) -> int:
    p = args.p()
    number = talk.comment_url(p, args.url)
    logs = p.claim()
    with locked(logs, "lessons"):
        found = rows(logs)
        before = [r for r in found if _key(r["key"]) == _key(args.key) and r["type"] in ("first", "again")]
        if any(r["url"] == args.url for r in before):
            print("這一次已經記過")
            return OK
        hits = []
        if not before and not args.known_rule:
            if not args.search_file:
                raise DevflowError("未查完：先搜一次「第一次」留言，再把輸出給 --search-file：\n" + shlex.join(search_command(p, args.key)))
            listed = read_json(Path(args.search_file), "搜尋結果")
            if not isinstance(listed, list) or len(listed) >= SEARCH_LIMIT:
                raise DevflowError("未查完：搜尋結果到了上限或讀不懂，不能判定是第一次")
            hits = [r["number"] for r in listed if r.get("number") != number]
        again = bool(before or hits or args.known_rule)
        append_lines(logs / FILE, [{"type": "again" if again else "first", "key": args.key, "url": args.url, "at": iso(args.now),
                                    "numbers": sorted({number, *([args.issue] if args.issue else [])})}])
    if again:
        print("第二次：編成會失敗的檢查。依序選第一個做得到的層：" + "、".join(LAYERS))
        print("另建任務後跑 lesson task，或在同一個 PR 補檢查並跑 lesson prove；結案時會列出還沒處理的")
    else:
        print(f"第一次：留言第一行要是「{p.text('first_time')}{args.key}」，下次才查得到")
    return OK


def cmd_task(args) -> int:
    p = args.p()
    logs = p.claim()
    if not any(_key(r["key"]) == _key(args.key) and r["type"] == "again" for r in rows(logs)):
        raise DevflowError(f"沒有第二次的紀錄：{args.key}")
    append_lines(logs / FILE, [{"type": "task", "key": args.key, "issue": args.issue, "at": iso(args.now)}])
    print(f"由 #{args.issue} 處理")
    return OK


def cmd_prove(args) -> int:
    """在暫存 worktree 跑兩次：修正後要過，把 --path 換回 --base 的版本後要失敗。"""
    p = args.p()
    argv = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
    if not argv:
        raise DevflowError("在 -- 後面寫要跑的檢查", USAGE)
    git = p.tool("git")
    if slots.git(p, "status", "--porcelain", "--untracked-files=no"):
        raise DevflowError("還有沒 commit 的改動；證明的是 commit，不是工作樹")
    head = slots.git(p, "rev-parse", "HEAD")
    base = slots.git(p, "rev-parse", "--verify", f"{args.base}^{{commit}}")
    changed = slots.git(p, "diff", "--name-only", f"{base}..{head}").splitlines()
    table = p["lessons"]["table"]
    why: list[str] = []
    notes = by_hand(p, why, [f"規則對照表 {table} 沒有更新"] if table and table not in changed else [])
    if why:
        raise DevflowError(why[0])
    for x in args.path:
        if not any(c == x or c.startswith(x.rstrip("/") + "/") for c in changed):
            raise DevflowError(f"--path {x} 在 {base[:7]}..{head[:7]} 沒有改動，換回去也不會紅")
    folder = Path(tempfile.mkdtemp(prefix="devflow-prove-"))
    tree = folder / "tree"
    try:
        slots.git(p, "worktree", "add", "--quiet", "--detach", str(tree), head)
        green = run(argv, cwd=tree, timeout=args.timeout)
        if green.returncode:
            raise DevflowError(f"修正後就沒過（exit {green.returncode}）：\n{(green.stdout + green.stderr)[-1500:]}")
        slots.git(p, "checkout", "--quiet", "--force", head, cwd=tree)
        for x in args.path:
            slots.git(p, "rm", "-r", "--quiet", "--force", "--ignore-unmatch", "--", x, cwd=tree)
            if slots.git(p, "ls-tree", "-r", "--name-only", base, "--", x):
                slots.git(p, "checkout", "--quiet", base, "--", x, cwd=tree)
        red = run(argv, cwd=tree, timeout=args.timeout)
    finally:
        run([git, "worktree", "remove", "--force", str(tree)], cwd=p.root)
        shutil.rmtree(folder, ignore_errors=True)
        run([git, "worktree", "prune"], cwd=p.root)
    if red.returncode in (0, 126, 127):
        raise DevflowError("換回錯的版本仍然通過，這條檢查擋不住" if not red.returncode else f"檢查命令沒有跑起來（exit {red.returncode}），不算紅")
    tail = (red.stdout + red.stderr).strip().splitlines()[-5:]
    append_lines(p.claim() / FILE, [{"type": "proof", "key": args.key, "layer": args.layer, "head": head, "base": base, "paths": args.path,
                                     "argv": argv, "red_exit": red.returncode, "red_tail": tail, "at": iso(args.now)}])
    print(f"紅（{', '.join(args.path)} 換回 {base[:7]}）：exit {red.returncode}")
    print("\n".join("  " + t for t in tail))
    print(f"綠（{head[:7]}）：exit 0")
    remind(notes)
    return OK


def cmd_list(args) -> int:
    p = args.p()
    left = unresolved(p.logs)
    for r in left:
        print(f"第二次還沒處理：{r['key']} {r['url']}")
    print(f"{len(left)} 件待處理")
    return REFUSED if left else OK


def register(sub) -> None:
    c = sub.add_parser("lesson", help="同類錯誤：第一次記錄、第二次編成檢查")
    s = c.add_subparsers(dest="sub", required=True)
    x = s.add_parser("record", help="記一次錯誤，判斷是不是第二次")
    x.add_argument("--key", required=True, help="指令、檔名或錯誤訊息裡的固定字串")
    x.add_argument("--url", required=True, help="寫明經過的留言連結")
    x.add_argument("--issue", type=int, help="任務 Issue（留言在 PR 時）")
    x.add_argument("--search-file", help="搜尋「第一次」留言的 JSON")
    x.add_argument("--known-rule", action="store_true", help="對照表已列、只靠人遵守的規則：再犯直接算第二次")
    x.set_defaults(run=cmd_record)
    x = s.add_parser("task", help="第二次的錯誤交給哪張任務")
    x.add_argument("--key", required=True)
    x.add_argument("--issue", type=int, required=True)
    x.set_defaults(run=cmd_task)
    x = s.add_parser("prove", help="證明檢查會先紅後綠")
    x.add_argument("--key", required=True)
    x.add_argument("--layer", choices=LAYERS[:4], required=True)
    x.add_argument("--base", required=True, help="修正前的 commit")
    x.add_argument("--path", action="append", required=True, help="修正的程式（不是新檢查本身），可重複")
    x.add_argument("--timeout", type=int, default=600)
    x.add_argument("argv", nargs="...", help="-- 後面接檢查命令")
    x.set_defaults(run=cmd_prove)
    s.add_parser("list", help="第二次還沒處理的").set_defaults(run=cmd_list)
