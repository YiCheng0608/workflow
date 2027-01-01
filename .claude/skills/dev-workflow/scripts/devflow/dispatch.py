"""派工：前提全過才建 worktree；一張單一個 worktree、一條 branch，從剛 fetch 的 base 開始。

離開碼：1 什麼都沒建；3 worktree 已建、後面某一步失敗（不重跑，照訊息接續）。"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import time
from pathlib import Path

from . import access, coordinator, intake, paths, slots, snapshot, talk
from .util import OK, PARTIAL, REFUSED, USAGE, DevflowError, by_hand, iso, read_json, read_text, remind, run, write_json


def _no_workflows(p, branch: str) -> bool:
    """剛 fetch 的 base 上確定沒有任何 GitHub workflow 檔；fetch 太舊、最近一次沒抓 base、讀不到都不算確定。"""
    age = fetched_minutes(p)
    sha = slots.git(p, "rev-parse", "--verify", "--quiet", f"refs/remotes/{p['remote']}/{branch}^{{commit}}", check=False)
    if not sha or age is None or age > p["dispatch"]["remote_must_be_fresh_minutes"]:
        return False
    if not re.search(rf"^{sha}\t.*\tbranch '{re.escape(branch)}' of ", fetch_head(p).read_text(encoding="utf-8"), re.M):
        return False
    return not slots.git(p, "ls-tree", "-r", "--full-tree", "--name-only", sha, "--", ".github/workflows/")


def base_ci(p, snap, branch: str) -> tuple[str, dict | None]:
    """base 最新一次 push CI：green、red、pending、unread；none 是 base 上還沒有任何 workflow 檔，不可能有 run。"""
    rows = [r for r in snap.doc.get("runs", []) if r.get("headBranch", branch) == branch]
    if snap.problem or "runs" not in snap.doc:
        return "unread", None
    if not rows:
        return ("none" if _no_workflows(p, branch) else "unread"), None
    last = max(rows, key=lambda r: r.get("databaseId") or 0)
    if (last.get("status") or "").lower() != "completed":
        done = [r for r in rows if (r.get("status") or "").lower() == "completed"]
        if done and (max(done, key=lambda r: r["databaseId"]).get("conclusion") or "").lower() != "success":
            return "red", last  # 前一次是紅的，新的還沒證明修好
        return "pending", last
    return ("green" if (last.get("conclusion") or "").lower() == "success" else "red"), last


def record_path(logs, number: int) -> Path:
    return logs / "dispatch" / f"{number}.json"


def conflicts(p, logs, number: int, mine: list[str]) -> list[str]:
    """和其他進行中任務的白名單或實際改動重疊的地方。"""
    def touch(a: str, b: str) -> bool:
        a2, b2 = a.rstrip("/"), b.rstrip("/")
        return a2 == b2 or a2.startswith(b2 + "/") or b2.startswith(a2 + "/") or intake.matches(a, [b]) or intake.matches(b, [a])

    out = []
    for n, trees in slots.tasks(p).items():
        if n == number:
            continue
        path = record_path(logs, n)
        theirs = set(read_json(path, "派工紀錄").get("whitelist", [])) if path.is_file() else set()
        for w in trees:
            if w.dirty is None:
                out.append(f"#{n}：讀不了 {w.path}，不能確認有沒有重疊")
                continue
            theirs.update(intake.changed(p, p.base_ref, w.head))
            status = run([p.tool("git"), "status", "--porcelain", "-z"], cwd=Path(w.path)).stdout
            theirs.update(x[3:] for x in status.split("\0") if len(x) > 3)
        hit = sorted({f"{a}" for a in mine for b in theirs if touch(a, b)})
        if hit:
            out.append(f"#{n} 也會改 {'、'.join(hit[:5])}")
    return out


def fetch_head(p) -> Path:
    path = Path(slots.git(p, "rev-parse", "--git-path", "FETCH_HEAD"))
    return path if path.is_absolute() else p.root / path


def fetched_minutes(p) -> float | None:
    try:
        return (time.time() - fetch_head(p).stat().st_mtime) / 60
    except OSError:
        return None


def preflight(p, args, logs) -> dict:
    """全部前提；一次列出所有不符。out 是 stock-lab 的 dispatch.sh 會擋的，soft 是它留給統籌核對的。"""
    snap = snapshot.load(p, args.now).need()
    issue = snap.issue(args.issue)
    body = issue.get("body") or ""
    out, soft = [f"Issue：{x}" for x in intake.issue_problems(p, body)], []
    if (issue.get("state") or "").upper() != "OPEN":
        soft.append(f"Issue #{args.issue} 不是 open")
    if not (issue.get("title") or "").startswith(p.text("task_title")):
        soft.append(f"標題不是 {p.text('task_title')} 開頭")
    soft += [f"Issue：{x}" for x in intake.issue_reminders(p, body)]
    opened = None
    if snap.complete("issues") and snap.complete("prs"):
        opened = {t["number"] for k in ("issues", "prs") for t in snap.rows(k)}
    soft += [f"依賴未完成：{x}" for x in slots.waits(p, issue, opened)]
    task_file = Path(args.task_file)
    task_file = Path(task_file if task_file.is_absolute() else Path.cwd() / task_file).resolve()
    trees = slots.worktrees(p)
    if any(paths.overlaps(task_file, Path(w.path).resolve()) for w in trees):
        soft.append("任務檔要放 worktree 外（換手、清理後仍在）")
    bad, unfilled, text = intake.task_problems(p, args.issue, body, task_file)
    out += [f"任務檔：{x}" for x in bad]
    soft += [f"任務檔：{x}" for x in unfilled]
    mine = intake.whitelist(p, text)
    branch = f"task/{args.issue}-{args.slug}"
    if slots.git(p, "for-each-ref", f"refs/heads/{branch}"):
        out.append(f"已有本地 branch {branch}")
    if args.issue in slots.tasks(p):
        soft.append(f"#{args.issue} 已有 worktree，先確認不是重派；中斷的用 recover 接續")
    elif slots.git(p, "for-each-ref", f"refs/heads/task/{args.issue}-*"):
        soft.append(f"#{args.issue} 已有別的本地 branch")
    r = slots.report(p, snap, args.now)
    if r.free is None:
        soft.append("名額未查完")
    elif r.free < 1:
        soft.append(f"沒有名額：已用 {r.used}／{p['slots']}")
    if hold := slots.quiet(p, args.now):
        soft.append(f"{hold[0]}～{hold[1]} 不派新工")
    hits = conflicts(p, logs, args.issue, mine)
    if hits and not args.allow_overlap:
        soft += [f"檔案衝突：{x}；先協調順序，確定可並行就加 --allow-overlap <理由> 記下來" for x in hits]
    base = args.base or p["base_branch"]
    if base != p["base_branch"] and base not in p["integration_branches"]:
        soft.append(f"{base} 不在 integration_branches，合併與結案都不收")
    ci, _ = base_ci(p, snap, p["base_branch"])
    if ci == "red" and not args.fixes_base_ci:
        soft.append(f"{p['base_branch']} 的 CI 是紅的，先修；修它的任務加 --fixes-base-ci")
    if ci == "unread":
        soft.append(f"{p['base_branch']} 的 CI 未查完")
    if ci == "none":
        soft.append(f"{p['base_branch']} 還沒有 CI workflow，沒有主線 CI 可看")
    age = fetched_minutes(p)
    limit = p["dispatch"]["remote_must_be_fresh_minutes"]
    if age is None or age > limit:
        out.append(f"{limit} 分鐘內沒有 fetch：先跑 git fetch {p['remote']}")
    ref = f"{p['remote']}/{base}"
    sha = slots.git(p, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    if not sha:
        out.append(f"讀不到 {ref}")
    probe = p.worktree_root if p["dispatch"]["backend"] == "git" else Path(trees[0].path)
    while not probe.exists():
        probe = probe.parent
    free = shutil.disk_usage(probe).free / 1e9
    if free < p["dispatch"]["host_min_gb"]:
        out.append(f"磁碟只剩 {free:.0f} GB，低於 {p['dispatch']['host_min_gb']} GB")
    out += access.blocked([*access.git_dirs(p), p.logs, *([p.worktree_root] if p["dispatch"]["backend"] == "git" else [])])
    notes = by_hand(p, out, soft)
    if out:
        remind(notes)
        raise DevflowError("未派工，什麼都沒建：\n- " + "\n- ".join(out))
    return {"branch": branch, "base": base, "ref": ref, "sha": sha, "whitelist": mine, "task_file": task_file,
            "ac": len(intake.ac(body)), "remind": notes, "main": Path(trees[0].path)}


def _make(p, args, plan) -> Path:
    name = f"task-{args.issue}-{args.slug}"
    if p["dispatch"]["backend"] == "git":
        target = p.worktree_root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        slots.git(p, "worktree", "add", "--quiet", "--no-track", "-b", plan["branch"], str(target), plan["sha"])
        return target
    done = run([p.tool("orca"), "worktree", "create", "--repo", f"path:{plan['main']}", "--name", name,
                "--no-parent", "--setup", "skip", "--base-branch", plan["ref"], "--json"], cwd=p.root)
    try:
        tree = json.loads(done.stdout)["result"]["worktree"]
        target, branch = Path(tree["path"]), tree["branch"].removeprefix("refs/heads/")
    except (ValueError, KeyError, TypeError):
        raise DevflowError(f"orca worktree create 沒有回傳 worktree：{(done.stdout or done.stderr).strip()[:300]}；先查 orca worktree list 再決定要不要重跑", PARTIAL) from None
    if branch != plan["branch"]:
        slots.git(p, "branch", "-m", branch, plan["branch"], cwd=target)
    return target


def launch(p, number: int, target: Path, task_file: Path, role: str = "engineer") -> str:
    """啟動代理的 shell 命令。任務目錄以設定傳入，讀任務檔不跳信任框。"""
    provider = p["dispatch"]["provider"]
    agent = p["agents"][provider]
    settings = json.dumps({"permissions": {"additionalDirectories": [task_file.parent.as_posix()]}}, separators=(",", ":"))
    argv = coordinator.fill(agent["launch"], {**agent[role], "settings": settings, "task_dir": task_file.parent.as_posix(), "worktree": target})
    env = {"COMPOSE_PROJECT_NAME": f"task-{number}", **p["dispatch"]["launch_env"]}
    if role == "review":  # hook 靠它分辨：審查不留言，也不算這張單的工程師
        env.update({"COMPOSE_PROJECT_NAME": f"t{number}-review", coordinator.ROLE: "reviewer"})
    return " ".join([*(f"{k}={shlex.quote(str(v))}" for k, v in env.items()), shlex.join(argv)])


def cmd_dispatch(args) -> int:
    p = args.p()
    if args.issue < 1 or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", args.slug):
        raise DevflowError("<issue> 是正整數，<slug> 只用 a-z、0-9、-", USAGE)
    if args.check:
        logs = p.claim()
        plan = preflight(p, args, logs)
        print(f"可派工：{plan['branch']} 從 {plan['ref']}（{plan['sha'][:7]}）")
        remind(plan["remind"])
        return OK
    with coordinator.critical(p, args, f"派工 #{args.issue}") as (logs, me):
        plan = preflight(p, args, logs)
        target = _make(p, args, plan)
        try:
            head = slots.git(p, "rev-parse", "HEAD", cwd=target)
            if head != plan["sha"]:
                raise DevflowError(f"新 worktree 的 HEAD {head[:7]} 不是 {plan['ref']} 的 {plan['sha'][:7]}")
            old = record_path(logs, args.issue)  # 同一張單的第二個 worktree：前一個的白名單仍要比衝突
            before = read_json(old, "派工紀錄").get("whitelist", []) if old.is_file() and len(slots.tasks(p).get(args.issue, [])) > 1 else []
            write_json(old, {
                "issue": args.issue, "branch": plan["branch"], "base": plan["base"], "base_sha": plan["sha"], "ac": plan["ac"],
                "whitelist": list(dict.fromkeys([*before, *plan["whitelist"]])), "overlap_reason": args.allow_overlap or "", "at": iso(args.now), "by": me})
        except (DevflowError, OSError) as e:
            raise DevflowError(f"worktree 已建在 {target}，但 {e}；未啟動工程師", PARTIAL) from None
    print(json.dumps({"issue": args.issue, "worktree": str(target), "branch": plan["branch"], "head": plan["sha"],
                      "task_file": str(plan["task_file"])}, ensure_ascii=False))
    remind(plan["remind"])
    if p["project_number"]:
        print(f"看板設「{p.text('board_doing')}」")
    command = launch(p, args.issue, target, plan["task_file"])
    if p["dispatch"]["backend"] == "orca":
        print("接著開 terminal、等閒置、讀畫面，再用 dispatch-send 取得送出命令：")
        print(shlex.join(["orca", "terminal", "create", "--worktree", f"path:{target}", "--title", f"#{args.issue} {args.slug}", "--command", command, "--json"]))
        print("orca terminal wait --terminal <handle> --for tui-idle --timeout-ms 60000 --json")
        print("orca terminal read --terminal <handle> --screen --json > <畫面檔>")
    else:
        print(f"在 {target} 啟動：{command}")
        if p["dispatch"]["provider"] == "codex":
            print(f"Codex 要的 --add-dir 先在那裡看：devflow.py preflight --role engineer --issue {args.issue}")
        print("再送：" + p.text("dispatch_notice").format(task_file=plan["task_file"]))
    return OK


def cmd_review(args) -> int:
    """印出獨立審查 session 的啟動方式；不建立任何東西。"""
    p = args.p()
    with coordinator.acting(p, args):
        if args.pr < 1:
            raise DevflowError("<pr> 是正整數", USAGE)
        task_file, target = Path(args.task_file).resolve(), Path(args.worktree).resolve() if args.worktree else p.main
        if not task_file.is_file() or not read_text(task_file, "審查任務檔").strip():
            raise DevflowError(f"審查任務檔不存在或是空的：{task_file}")
        if not any(Path(w.path).resolve() == target for w in slots.worktrees(p)):
            raise DevflowError(f"不是這個專案的 checkout：{target}")
        command = launch(p, args.pr, target, task_file, "review")
        if talk.on_orca(p):
            print(shlex.join(["orca", "terminal", "create", "--worktree", f"path:{target}", "--title", f"審查 PR #{args.pr}", "--command", command, "--json"]))
            print("等閒置、讀畫面，沒有確認框再送：")
        else:
            print(f"在 {target} 開新的 terminal 啟動：{command}")
            print("再貼上：")
        print(p.text("review_notice").format(task_file=task_file))
    return OK


def cmd_send(args) -> int:
    p = args.p()
    with coordinator.acting(p, args) as (logs, _):
        if not record_path(logs, args.issue).is_file():
            raise DevflowError(f"沒有 #{args.issue} 的派工紀錄")
        task_file = Path(args.task_file).resolve()
        if not task_file.is_file():
            raise DevflowError(f"任務檔不存在：{task_file}")
        if why := talk.check_screen(p, args.screen_file, args.terminal):
            raise DevflowError(f"未送出：{why}。使用者選完後重讀畫面，再跑 dispatch-send；不要重跑 dispatch", REFUSED)
        print(talk.delivery(p, args.terminal, p.text("dispatch_notice").format(task_file=task_file)))
        if talk.is_chat(args.terminal):
            print("送出後用它印的 requestId 跑 orca agent wait <requestId>，看收下的那個回合；不要重送")
        else:
            print("送出後沒看到 turn_started 就先讀 terminal，不要重送")
    return OK


def cmd_recover(args) -> int:
    """工程師中斷後先看落盤的東西，再決定接回或重派。"""
    p = args.p()
    logs = p.logs
    trees = slots.tasks(p).get(args.issue, [])
    path = record_path(logs, args.issue)
    record = read_json(path, "派工紀錄") if path.is_file() else {}
    print(f"派工紀錄：{record.get('branch', '沒有')}（{record.get('at', '-')}）")
    if not trees:
        print("沒有 worktree")
    for w in trees:
        ref = f"{p['remote']}/{record.get('base', p['base_branch'])}"
        print(f"worktree {w.path}（{w.branch or 'detached'}，HEAD {w.head[:7]}）")
        for text in slots.git(p, "log", "--oneline", f"{ref}..{w.head}", check=False).splitlines() or ["沒有新 commit"]:
            print(f"  commit {text}")
        if w.dirty is None:
            print("  讀不了 git status")
        for text in slots.git(p, "status", "--short", cwd=Path(w.path), check=False).splitlines() if w.dirty else []:
            print(f"  未 commit {text}")
    folder = p.task_root / f"t{args.issue}"
    files = sorted((f for f in folder.rglob("*") if f.is_file()), key=lambda f: -f.stat().st_mtime) if folder.is_dir() else []
    print(f"暫存 {folder}：{len(files)} 個檔")
    for f in files[:20]:
        print(f"  {iso(f.stat().st_mtime)} {f.stat().st_size} {f.relative_to(folder)}")
    for s in sorted((logs / "sessions").glob("*.json")):
        doc = read_json(s, "session 狀態")
        if doc.get("issue") == args.issue:
            print(f"session {doc['session_id']} {doc['state']}（{doc['at']}）：{doc.get('message', '')}")
    print("有成果就接回原 session 或在同一個 worktree 續做，不重派")
    return OK


def register(sub) -> None:
    c = sub.add_parser("dispatch", help="檢查前提並建立任務的 worktree 與 branch")
    c.add_argument("issue", type=int)
    c.add_argument("slug")
    c.add_argument("--task-file", required=True)
    c.add_argument("--base", help="長期整合分支；預設 base_branch")
    c.add_argument("--allow-overlap", metavar="理由")
    c.add_argument("--fixes-base-ci", action="store_true", help="這個任務就是修主線的紅")
    c.add_argument("--check", action="store_true", help="只檢查，不建立")
    c.add_argument("--session")
    c.set_defaults(run=cmd_dispatch)
    c = sub.add_parser("dispatch-send", help="畫面沒有確認框時，印出送任務的命令")
    c.add_argument("issue", type=int)
    c.add_argument("--task-file", required=True)
    c.add_argument("--terminal", required=True, help="terminal handle，或 Chat 的 orca_session_id:<id>")
    c.add_argument("--screen-file", help="orca terminal read --screen --json 的輸出，Chat 是 orca agent show --json；backend 是 orca 時必填")
    c.add_argument("--session")
    c.set_defaults(run=cmd_send)
    c = sub.add_parser("review-launch", help="印出獨立審查 session 的啟動命令")
    c.add_argument("pr", type=int)
    c.add_argument("--task-file", required=True, help="照審查任務模板寫好的檔")
    c.add_argument("--worktree", help="在哪個 checkout 審；預設管理 checkout")
    c.add_argument("--session")
    c.set_defaults(run=cmd_review)
    c = sub.add_parser("recover", help="背景中斷時列出已落盤的成果")
    c.add_argument("issue", type=int)
    c.set_defaults(run=cmd_recover)
