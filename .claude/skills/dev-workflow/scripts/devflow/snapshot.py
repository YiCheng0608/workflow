"""GitHub 的唯讀快照。這個工具不連網：`snapshot commands` 印出要跑的 gh 唯讀命令，代理跑完把
JSON 交給 `snapshot import`，其他檢查只讀匯入後的檔。

快照記得每一份查詢完不完整。筆數到了查詢上限就是「未查完」；未查完時不判定「不存在」。"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

from .util import OK, REFUSED, SETUP, USAGE, DevflowError, epoch, iso, read_json, write_json

FILE = "snapshot.json"
LIMITS = {"issues": 200, "prs": 100, "merged": 50, "runs": 50, "board": 200}
COMMENT_PAGE = 100
ISSUE_FIELDS = "number,title,state,url,body,labels,milestone,comments"
PR_FIELDS = ("number,title,state,url,body,labels,headRefName,headRefOid,baseRefName,isDraft,"
             "mergeStateStatus,statusCheckRollup,mergeCommit,mergedAt,comments")


def commands(p) -> list[list[str]]:
    repo = p["github_repo"]
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise DevflowError("github_repo 要設成 owner/name", SETUP)
    r = ["--repo", repo]
    out = [
        ["gh", "issue", "list", *r, "--state", "open", "--limit", str(LIMITS["issues"]), "--json",
         ISSUE_FIELDS + ",blockedBy"],
        ["gh", "pr", "list", *r, "--state", "open", "--limit", str(LIMITS["prs"]), "--json", PR_FIELDS],
        ["gh", "pr", "list", *r, "--state", "merged", "--limit", str(LIMITS["merged"]), "--json", PR_FIELDS],
    ]
    out += [["gh", "run", "list", *r, "--branch", branch, "--event", "push", "--workflow", p["review"]["base_ci_workflow"],
             "--limit", str(LIMITS["runs"]), "--json", "databaseId,headSha,status,conclusion,createdAt,url,headBranch"]
            for branch in (p["base_branch"], *p["integration_branches"])]
    if p["project_number"]:
        out.append(["gh", "project", "item-list", str(p["project_number"]), "--owner", repo.split("/")[0],
                    "--limit", str(LIMITS["board"]), "--format", "json"])
    if p["governance_issue"]:
        out.append(["gh", "issue", "view", str(p["governance_issue"]), *r, "--json", ISSUE_FIELDS])
    return out


def _rows(value, name: str) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise DevflowError(f"{name} 要是 gh --json 印出的陣列", USAGE)
    return value


def _authored(comments) -> bool:
    """讀得到留言，而且每則都有 GitHub 給的作者身分；缺了就不能判斷誰說的。"""
    return isinstance(comments, list) and all(isinstance(c, dict) and isinstance(c.get("authorAssociation"), str) and c["authorAssociation"]
                                              for c in comments)


def _threads(rows: list[dict], name: str) -> list[dict]:
    out = []
    for row in rows:
        if not isinstance(row.get("number"), int):
            raise DevflowError(f"{name} 有一筆沒有 number", USAGE)
        comments = row.get("comments")
        out.append({**row, "comments": comments if isinstance(comments, list) else [],
                    # 沒帶 comments 欄位或剛好滿一頁，都可能還有沒讀到的
                    "comments_complete": _authored(comments) and len(comments) < COMMENT_PAGE})
    return out


def build(files: dict, threads: list[Path], fetched_at: float) -> dict:
    snap = {"fetched_at": iso(fetched_at), "complete": {}}
    for key in LIMITS:
        given = files.get(key)
        if given is None:
            snap[key], snap["complete"][key] = [], False
            continue
        if key == "runs":  # 每個長期分支一份
            parts = [_rows(read_json(x, "--runs "), "--runs") for x in given]
            snap[key] = [r for part in parts for r in part]
            snap["complete"][key] = all(len(part) < LIMITS[key] for part in parts)
            continue
        value = read_json(given, f"--{key} ")
        if key == "board":
            total = value.get("totalCount") if isinstance(value, dict) else None
            rows = _rows(value.get("items") if isinstance(value, dict) else None, "--board")
            complete = isinstance(total, int) and total <= len(rows)
        else:
            rows = _rows(value, f"--{key}")
            complete = len(rows) < LIMITS[key]
        snap[key] = _threads(rows, f"--{key}") if key in ("issues", "prs", "merged") else rows
        snap["complete"][key] = complete
    # gh issue view／pr view 會讀完全部留言，蓋過清單裡只讀一頁的那份
    snap["threads"] = []
    for path in threads:
        row = read_json(path, "--thread ")
        one = _threads(_rows([row], "--thread"), "--thread")[0]
        one["comments_complete"] = _authored(row.get("comments"))
        snap["threads"].append(one)
    return snap


class Snapshot:
    def __init__(self, doc: dict | None, now: float, max_age_minutes: int):
        self.doc = doc or {}
        self.at = epoch(self.doc.get("fetched_at"))
        self.age = None if self.at is None else now - self.at
        if doc is None:
            self.problem = "沒有快照（先跑 snapshot commands 與 snapshot import）"
        elif self.at is None:
            self.problem = "快照沒有時間"
        elif self.age < -60:
            self.problem = f"快照時間在未來：{self.doc['fetched_at']}"
        elif self.age > max_age_minutes * 60:
            self.problem = f"快照是 {int(self.age // 60)} 分鐘前的，超過 {max_age_minutes} 分鐘"
        else:
            self.problem = ""

    def need(self) -> "Snapshot":
        if self.problem:
            raise DevflowError(f"未查完：{self.problem}", SETUP)
        return self

    def rows(self, key: str) -> list[dict]:
        found = {r["number"]: r for r in self.doc.get(key, []) if "number" in r}
        for t in self.doc.get("threads", []):
            is_pr = "headRefName" in t
            state = (t.get("state") or "").upper()
            fits = {"issues": not is_pr and state == "OPEN", "prs": is_pr and state == "OPEN",
                    "merged": is_pr and state == "MERGED"}[key]
            if fits:
                found[t["number"]] = {**found.get(t["number"], {}), **t}
            else:
                found.pop(t["number"], None)
        return list(found.values())

    def complete(self, key: str) -> bool:
        return not self.problem and bool(self.doc.get("complete", {}).get(key))

    def thread(self, number: int) -> dict | None:
        for t in self.doc.get("threads", []):
            if t["number"] == number:
                return t
        for key in ("issues", "prs", "merged"):
            for t in self.rows(key):
                if t["number"] == number:
                    return t
        return None

    def issue(self, number: int) -> dict:
        t = self.thread(number)
        if t is None or "headRefName" in t:
            raise DevflowError(
                f"快照沒有 Issue #{number}；用 gh issue view {number} --json {ISSUE_FIELDS} 取得，以 --thread 匯入", SETUP)
        return t

    def pr(self, number: int) -> dict:
        t = self.thread(number)
        if t is None or "headRefName" not in t:
            raise DevflowError(
                f"快照沒有 PR #{number}；用 gh pr view {number} --json {PR_FIELDS} 取得，以 --thread 匯入", SETUP)
        return t


def load(p, now: float) -> Snapshot:
    path = p.logs / FILE
    doc = read_json(path, "快照") if path.is_file() else None
    return Snapshot(doc, now, p["snapshot_max_age_minutes"])


def cmd_commands(args) -> int:
    for argv in commands(args.p()):
        print(shlex.join(argv))
    return OK


def cmd_import(args) -> int:
    p = args.p()
    files = {k: Path(getattr(args, k)) for k in LIMITS if k != "runs" and getattr(args, k)}
    sources = [*files.values(), *map(Path, args.runs), *map(Path, args.thread)]
    if args.runs:
        files["runs"] = [Path(x) for x in args.runs]
    threads = [Path(t) for t in args.thread]
    if not files and not threads:
        raise DevflowError("至少給一份 gh 輸出", USAGE)
    if args.fetched_at:
        at = epoch(args.fetched_at)
        if at is None:
            raise DevflowError(f"--fetched-at 要是帶時區的 ISO 時間：{args.fetched_at}", USAGE)
    else:  # 最舊的那份檔多舊，整份快照就多舊
        try:
            at = min(f.stat().st_mtime for f in sources)
        except OSError as e:
            raise DevflowError(f"讀不到快照來源（{e}）", SETUP) from None
    logs = p.claim()
    if args.add:
        old = load(p, args.now).need()
        extra = build({}, threads, at)
        if files:
            raise DevflowError("--add 只補 --thread，清單要整批重新匯入", USAGE)
        numbers = {t["number"] for t in extra["threads"]}
        snap = {**old.doc, "threads": [t for t in old.doc["threads"] if t["number"] not in numbers] + extra["threads"],
                "fetched_at": iso(min(at, old.at))}
    else:
        snap = build(files, threads, at)
    write_json(logs / FILE, snap)
    state = Snapshot(snap, args.now, p["snapshot_max_age_minutes"])
    print(f"快照 {snap['fetched_at']}：" + "、".join(
        f"{k} {len(snap[k])}{'' if state.complete(k) else '（未查完）'}" for k in LIMITS if k != "board" or p["project_number"] or snap[k])
        + f"、單張 {len(snap['threads'])}")
    if state.problem:
        print(state.problem)
        return REFUSED
    return OK


def register(sub) -> None:
    c = sub.add_parser("snapshot", help="GitHub 快照：印要跑的唯讀命令、匯入結果")
    s = c.add_subparsers(dest="sub", required=True)
    s.add_parser("commands", help="印出 gh 唯讀命令").set_defaults(run=cmd_commands)
    i = s.add_parser("import", help="匯入 gh 的 JSON 輸出")
    for key in LIMITS:
        i.add_argument(f"--{key}", **({"action": "append", "default": [], "help": "每個長期分支一份，可重複"} if key == "runs" else {}))
    i.add_argument("--thread", action="append", default=[], help="gh issue view／pr view 的輸出，可重複")
    i.add_argument("--add", action="store_true", help="只把 --thread 補進現有快照")
    i.add_argument("--fetched-at", help="取得時間；預設用來源檔最舊的修改時間")
    i.set_defaults(run=cmd_import)
