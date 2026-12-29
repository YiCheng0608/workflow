"""GitHub 的唯讀快照。整個工具只有這裡會連網，由 `snapshot fetch` 與 `events run` 呼叫：用 gh 既有的登入跑
`snapshot commands` 那份唯讀查詢並匯入。沒有網路時在別處跑印出的命令，把 JSON 交給 `snapshot import`。其他檢查只讀匯入後的檔。

快照記得每一份查詢完不完整。筆數到了查詢上限就是「未查完」；未查完時不判定「不存在」。"""

from __future__ import annotations

import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from .util import OK, REFUSED, SETUP, USAGE, DevflowError, epoch, iso, locked, one_line, read_json, write_json

FILE = "snapshot.json"
LIMITS = {"issues": 200, "prs": 100, "merged": 50, "runs": 50, "board": 200}
COMMENT_PAGE = 100
FUTURE_SECONDS = 60  # 快照時間比現在晚多少以內還當成時鐘誤差
FETCH_SECONDS = 120  # 整批查詢的時限
LOCK_SECONDS = 60  # 被強制結束的程序留下的鎖，過這麼久收回
NO_WORKFLOW = "could not find any workflows"  # gh run list 找不到那個 workflow 時的訊息
_SECRETS = ((re.compile(r"(?i)authorization:\s*(?:\w+\s+)?\S+|bearer\s+\S+|gh[a-z]_[\w.-]+|github_pat_[\w.-]+|[0-9a-f]{40,}"), "<遮蔽>"),
            (re.compile(r"://[^/\s]+@"), "://<遮蔽>@"))
ISSUE_FIELDS = "number,title,state,url,body,labels,milestone,comments"
PR_FIELDS = ("number,title,state,url,body,labels,headRefName,headRefOid,baseRefName,isDraft,"
             "mergeStateStatus,statusCheckRollup,mergeCommit,mergedAt,comments")


def queries(p) -> list[tuple[str, list[str]]]:
    """（快照的哪一份, gh 命令）；threads 是單張。"""
    repo = p["github_repo"]
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise DevflowError("github_repo 要設成 owner/name", SETUP)
    r = ["--repo", repo]
    out = [
        ("issues", ["gh", "issue", "list", *r, "--state", "open", "--limit", str(LIMITS["issues"]), "--json",
                    ISSUE_FIELDS + ",blockedBy"]),
        ("prs", ["gh", "pr", "list", *r, "--state", "open", "--limit", str(LIMITS["prs"]), "--json", PR_FIELDS]),
        ("merged", ["gh", "pr", "list", *r, "--state", "merged", "--limit", str(LIMITS["merged"]), "--json", PR_FIELDS]),
    ]
    out += [("runs", ["gh", "run", "list", *r, "--branch", branch, "--event", "push", "--workflow", p["review"]["base_ci_workflow"],
                      "--limit", str(LIMITS["runs"]), "--json", "databaseId,headSha,status,conclusion,createdAt,url,headBranch"])
            for branch in _branches(p)]
    if p["project_number"]:
        out.append(("board", ["gh", "project", "item-list", str(p["project_number"]), "--owner", repo.split("/")[0],
                              "--limit", str(LIMITS["board"]), "--format", "json"]))
    if p["governance_issue"]:
        out.append(("threads", ["gh", "issue", "view", str(p["governance_issue"]), *r, "--json", ISSUE_FIELDS]))
    return out


def commands(p) -> list[list[str]]:
    return [argv for _, argv in queries(p)]


def _branches(p) -> list[str]:
    return [p["base_branch"], *p["integration_branches"]]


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
    """從 gh 輸出的檔組出快照；runs 是一串檔。"""
    values = {k: [read_json(x, "--runs ") for x in v] if k == "runs" else read_json(v, f"--{k} ") for k, v in files.items()}
    return assemble(values, [read_json(x, "--thread ") for x in threads], fetched_at)


def assemble(values: dict, threads: list, fetched_at: float) -> dict:
    """從 gh 輸出的內容組出快照；沒有的那一份是未查完。"""
    snap = {"fetched_at": iso(fetched_at), "complete": {}}
    for key in LIMITS:
        value = values.get(key)
        if key not in values:
            snap[key], snap["complete"][key] = [], False
            continue
        if key == "runs":  # 每個長期分支一份
            parts = [_rows(x, "--runs") for x in value]
            snap[key] = [r for part in parts for r in part]
            snap["complete"][key] = all(len(part) < LIMITS[key] for part in parts)
            continue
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
    for row in threads:
        one = _threads(_rows([row], "--thread"), "--thread")[0]
        one["comments_complete"] = _authored(row.get("comments"))
        snap["threads"].append(one)
    return snap


def _gh_env(p) -> dict:
    """登入交給 gh。拿掉會讓 gh 印出請求內容或在 JSON 上色的變數，也不讓它停下來問。"""
    env = {k: v for k, v in p.env.items() if k not in ("GH_DEBUG", "DEBUG", "GH_FORCE_TTY", "CLICOLOR_FORCE")}
    return {**env, "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}


class Signals:
    """中止訊號只丟一次 SystemExit，之後再收到的都不理。`with SIGNALS:` 裡收到的先記著，離開時才丟：開子程序與收子程序時用。"""

    def __init__(self):
        self.held, self.got, self.thrown = 0, None, False

    def listen(self, *names: str) -> None:
        for name in names:
            number = getattr(signal, name, None)
            if number is not None and signal.getsignal(number) != signal.SIG_IGN:  # nohup 忽略的照舊忽略
                signal.signal(number, self._receive)

    def _receive(self, number, _frame) -> None:
        if self.got is None:
            self.got = number
        self._throw()

    def _throw(self) -> None:
        if self.got is not None and not self.held and not self.thrown:
            self.thrown = True
            sys.exit(128 + self.got)

    def __enter__(self) -> None:
        self.held += 1

    def __exit__(self, *_) -> None:
        self.held -= 1
        self._throw()


SIGNALS = Signals()
STOPS = ("SIGTERM", "SIGHUP", "SIGINT")


def stop(procs: list[subprocess.Popen]) -> None:
    """收掉還在跑的子程序與它們開的。呼叫的地方要放在兩層 finally 裡：訊號只丟一次，打斷了第一層還有第二層。"""
    with SIGNALS:
        left = [x for x in procs if x.poll() is None]
        for proc in left:
            try:
                if hasattr(os, "killpg"):
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except OSError:
                proc.kill()
        for proc in left:
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:  # 已送出 SIGKILL，卡在核心裡的不等
                pass


def _said(file) -> str:
    """gh 的錯誤訊息，像權杖或帳密的字遮掉。"""
    file.seek(0)
    text = file.read().decode("utf-8", "replace")
    for pattern, shown in _SECRETS:
        text = pattern.sub(shown, text)
    return one_line(text, 300)


def _branch(argv: list[str]) -> str:
    return argv[argv.index("--branch") + 1]


def _run_all(p, todo: list[tuple[str, list[str]]], seconds: float) -> tuple[list, set[int]]:
    """同時跑每個查詢，回傳（依序的 JSON, 還沒有 CI 的是第幾個）；其他任何一個不成就收掉其餘的並丟 DevflowError。
    不經 shell，輸出不落地成有名字的檔。"""
    gh, env, jobs = p.tool("gh"), _gh_env(p), []
    try:
        try:
            for key, argv in todo:
                out, err = tempfile.TemporaryFile(), tempfile.TemporaryFile()
                try:
                    with SIGNALS:
                        proc = subprocess.Popen([gh, *argv[1:]], cwd=p.root, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                                start_new_session=True)
                        jobs.append((f"{key}（{shlex.join(argv[:3])}）", proc, out, err))
                except OSError as e:
                    out.close()
                    err.close()
                    raise DevflowError(f"執行不了 gh（{e.strerror}）", SETUP) from None
            return _answers(p, todo, jobs, seconds)
        finally:
            stop([proc for _, proc, _, _ in jobs])
    finally:
        stop([proc for _, proc, _, _ in jobs])
        for _, _, out, err in jobs:
            out.close()
            err.close()


def _answers(p, todo, jobs, seconds: float) -> tuple[list, set[int]]:
    """等 _run_all 開的查詢都結束，讀出各自的 JSON。"""
    from . import dispatch  # dispatch 也用這個模組

    absent = set()
    end = time.monotonic() + seconds
    while True:
        codes = [proc.poll() for _, proc, _, _ in jobs]
        bad = {}  # 同一個原因只印一次
        for i, ((name, _, _, err), code) in enumerate(zip(jobs, codes)):
            if code and i not in absent:
                said = _said(err)
                # gh 說找不到，本機剛 fetch 的那個分支也確定沒有 workflow 檔：還沒有 CI，不是查詢失敗
                if todo[i][0] == "runs" and NO_WORKFLOW in said and dispatch._no_workflows(p, _branch(todo[i][1])):
                    absent.add(i)
                else:
                    bad.setdefault(f"exit {code}，{said or '沒有訊息'}", []).append(name)
        if bad:
            raise DevflowError("查詢失敗：" + "；".join(f"{'、'.join(names)}：{why}" for why, names in bad.items()), SETUP)
        if None not in codes:
            break
        if time.monotonic() > end:
            late = "、".join(name for (name, *_), code in zip(jobs, codes) if code is None)
            raise DevflowError(f"查詢超過 {seconds:g} 秒沒有結束：{late}", SETUP)
        time.sleep(0.05)
    values = []
    for i, (name, _, out, _) in enumerate(jobs):
        if i in absent:
            values.append(None)
            continue
        out.seek(0)
        try:
            values.append(json.loads(out.read().decode("utf-8-sig")))
        except ValueError:
            raise DevflowError(f"{name} 的輸出不是有效的 JSON", SETUP) from None
    return values, absent


def fetch(p, now: float, seconds: float = FETCH_SECONDS) -> tuple[dict, list[str]]:
    """連網跑 commands(p) 的唯讀查詢，回傳（快照, 說明）；不寫檔。now 是開始查詢的時間，也是快照的取得時間。
    每個查詢都會跑；確定還沒有 workflow 檔的分支沒有 CI 可查，runs 標未查完，其他不成的一律丟 DevflowError。"""
    todo, notes, values, threads = queries(p), [], {}, []
    found, absent = _run_all(p, todo, seconds)
    for i, ((key, argv), value) in enumerate(zip(todo, found)):
        if i in absent:
            notes.append(f"{_branch(argv)} 還沒有 workflow 檔，沒有 CI 可查")
        elif key == "threads":
            threads.append(value)
        elif key == "runs":
            values.setdefault(key, []).append(value)
        else:
            values[key] = value
    try:
        snap = assemble(values, threads, now)
    except DevflowError as e:
        raise DevflowError(f"gh 的輸出不對：{e}", SETUP) from None
    if absent:
        snap["complete"]["runs"] = False
    return snap, notes


def newer(path: Path, at: float, now: float) -> str:
    """path 那份快照比 at 新時是它的取得時間，不然是 ""。讀不懂的、時間在未來而不能用的不算。"""
    try:
        doc = read_json(path, "快照") if path.is_file() else None
    except DevflowError:
        return ""
    text = doc.get("fetched_at") if isinstance(doc, dict) else None
    there = epoch(text)
    return text if there is not None and at < there <= now + FUTURE_SECONDS else ""


class Snapshot:
    def __init__(self, doc: dict | None, now: float, max_age_minutes: int):
        self.doc = doc or {}
        self.at = epoch(self.doc.get("fetched_at"))
        self.age = None if self.at is None else now - self.at
        if doc is None:
            self.problem = "沒有快照（先跑 snapshot fetch；沒有網路時用 snapshot commands 與 snapshot import）"
        elif self.at is None:
            self.problem = "快照沒有時間"
        elif self.age < -FUTURE_SECONDS:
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


def _save(p, logs: Path, snap: dict, now: float) -> int:
    try:
        write_json(logs / FILE, snap)
    except OSError as e:
        raise DevflowError(f"寫不進 {logs / FILE}（{e.strerror or type(e).__name__}）。快照沒有更新。"
                           "在代理的沙箱裡時跑 devflow.py preflight 看要開放哪些位置", SETUP) from None
    state = Snapshot(snap, now, p["snapshot_max_age_minutes"])
    print(f"快照 {snap['fetched_at']}：" + "、".join(
        f"{k} {len(snap[k])}{'' if state.complete(k) else '（未查完）'}" for k in LIMITS if k != "board" or p["project_number"] or snap[k])
        + f"、單張 {len(snap['threads'])}")
    if state.problem:
        print(state.problem)
        return REFUSED
    return OK


@contextmanager
def _saving(logs: Path):
    """寫快照的鎖。拿不到多半是前一個被強制結束，說明會自己恢復。"""
    inside = False
    try:
        with locked(logs, "snapshot", stale=LOCK_SECONDS):
            inside = True
            yield
    except DevflowError as e:
        if inside:
            raise
        raise DevflowError(f"{e}。前一個 snapshot fetch 被強制結束時會留下這個鎖，最多 {LOCK_SECONDS} 秒後自動收回；"
                           "稍後再跑一次就好，不用自己刪。快照沒有更新", e.code) from None


def refresh(p, logs: Path, now: float, seconds: float) -> int:
    """抓一次並寫入快照，印結果。失敗丟 DevflowError，原本的快照不變；同時有較新的快照時留下那份。"""
    began = time.monotonic()
    try:
        snap, notes = fetch(p, now, seconds)
    except DevflowError as e:
        hint = "主線還沒有 workflow 檔時，先跑一次完整的 git fetch 再試。" if NO_WORKFLOW in str(e) else ""
        raise DevflowError(f"{e}\n快照沒有更新。{hint}沒有網路時改在別處跑 snapshot commands 印的命令，再用 snapshot import 匯入", e.code) from None
    for line in notes:
        print(line)
    try:
        with _saving(logs):  # 同時跑的依序比對再寫，較舊的不蓋掉較新的
            if at := newer(logs / FILE, epoch(snap["fetched_at"]), now + time.monotonic() - began):
                print(f"現有的快照較新（{at}），這次 {snap['fetched_at']} 開始抓的沒有寫入")
                return OK
            return _save(p, logs, snap, now)
    except BrokenPipeError:
        raise
    except OSError as e:
        raise DevflowError(f"寫不進 {logs}（{e.strerror or type(e).__name__}）。快照沒有更新", SETUP) from None


def cmd_fetch(args) -> int:
    if not 0 < args.timeout < float("inf"):
        raise DevflowError("--timeout 要是正的秒數", USAGE)
    p = args.p()
    logs = p.claim()
    SIGNALS.listen(*STOPS)  # 被外面中止時也要走到收掉子程序的那一步
    return refresh(p, logs, args.now, args.timeout)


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
    return _save(p, logs, snap, args.now)


def register(sub) -> None:
    c = sub.add_parser("snapshot", help="GitHub 快照：抓取、印要跑的唯讀命令、匯入結果")
    s = c.add_subparsers(dest="sub", required=True)
    f = s.add_parser("fetch", help="連網：用 gh 既有的登入跑 commands 那份唯讀查詢並匯入")
    f.add_argument("--timeout", type=float, default=FETCH_SECONDS, metavar="秒", help=f"整批查詢的時限，預設 {FETCH_SECONDS}")
    f.set_defaults(run=cmd_fetch)
    s.add_parser("commands", help="印出 gh 唯讀命令").set_defaults(run=cmd_commands)
    i = s.add_parser("import", help="離線：匯入 gh 的 JSON 輸出")
    for key in LIMITS:
        i.add_argument(f"--{key}", **({"action": "append", "default": [], "help": "每個長期分支一份，可重複"} if key == "runs" else {}))
    i.add_argument("--thread", action="append", default=[], help="gh issue view／pr view 的輸出，可重複")
    i.add_argument("--add", action="store_true", help="只把 --thread 補進現有快照")
    i.add_argument("--fetched-at", help="取得時間；預設用來源檔最舊的修改時間")
    i.set_defaults(run=cmd_import)
