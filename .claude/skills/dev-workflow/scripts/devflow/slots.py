"""並行名額：哪些任務占名額、哪些待辦可以派。只等合併、等外部（有期限）不占；判定不了的一律占。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import talk
from .util import DevflowError, first_line, one_line, run

HEAD = re.compile(r"head `([0-9a-f]{7,40})`")
GITHUB = "GitHub|noreply@github.com"


@dataclass
class Worktree:
    path: str
    head: str = ""
    branch: str = ""
    dirty: bool | None = None


@dataclass
class Verdict:
    issue: int
    counted: bool
    state: str  # developing | review | must-fix | ci-red | merge-only | external | closing | unknown
    reason: str
    worktrees: list = field(default_factory=list)


def git(p, *args, cwd=None, check=True) -> str:
    done = run([p.tool("git"), *args], cwd=cwd or p.root)
    if check and done.returncode:
        raise DevflowError(f"git {args[0]} 失敗：{done.stderr.strip()}")
    return done.stdout.rstrip("\n") if not done.returncode else ""


def has_commit(p, sha: str) -> bool:
    return run([p.tool("git"), "cat-file", "-e", f"{sha}^{{commit}}"], cwd=p.root).returncode == 0


def is_ancestor(p, a: str, b: str) -> bool:
    return run([p.tool("git"), "merge-base", "--is-ancestor", a, b], cwd=p.root).returncode == 0


def worktrees(p) -> list[Worktree]:
    out = []
    for text in git(p, "worktree", "list", "--porcelain").splitlines():
        key, _, value = text.partition(" ")
        if key == "worktree":
            out.append(Worktree(value))
        elif key == "HEAD":
            out[-1].head = value
        elif key == "branch":
            out[-1].branch = value.removeprefix("refs/heads/")
    return out


def task_number(w: Worktree) -> int | None:
    """目錄名 task-<n>-* 優先，再看 branch task/<n>-*。"""
    m = re.match(r"task-(\d+)(?:-|$)", Path(w.path).name) or re.match(r"task/(\d+)(?:-|$)", w.branch)
    return int(m[1]) if m else None


def tasks(p) -> dict[int, list[Worktree]]:
    out: dict[int, list[Worktree]] = {}
    for w in worktrees(p)[1:]:
        if (n := task_number(w)) is not None:
            done = run([p.tool("git"), "status", "--porcelain"], cwd=Path(w.path)) if Path(w.path).is_dir() else None
            w.dirty = None if done is None or done.returncode else bool(done.stdout.strip())
            out.setdefault(n, []).append(w)
    return out


def latest_checks(rollup) -> dict[str, dict]:
    """每個檢查名稱最新的結果；被取消的 run 在有其他 run 時不採用。"""
    rows = []
    for c in rollup or []:
        name = c.get("name") or c.get("context")
        if not name:
            continue
        if c.get("context") and not c.get("name"):
            state = (c.get("state") or "").upper()
            c = {**c, "status": "IN_PROGRESS" if state in ("PENDING", "EXPECTED") else "COMPLETED", "conclusion": state}
        m = re.search(r"/runs/(\d+)", c.get("detailsUrl") or "")
        rows.append({"name": name, "workflow": c.get("workflowName") or "", "run": int(m[1]) if m else 0,
                     "at": c.get("startedAt") or "", "url": c.get("detailsUrl") or c.get("targetUrl") or "",
                     "result": (c.get("conclusion") or "").upper() if (c.get("status") or "").upper() == "COMPLETED" else "PENDING"})
    cancelled = {(r["workflow"], r["run"]) for r in rows if r["result"] == "CANCELLED" and r["run"]}
    out = {}
    for name in dict.fromkeys(r["name"] for r in rows):
        mine = [r for r in rows if r["name"] == name]
        kept = [r for r in mine if (r["workflow"], r["run"]) not in cancelled]
        # 還沒開始的重跑沒有時間，排在最新
        out[name] = max(kept or mine, key=lambda r: (r["run"], r["at"] == "" or r["at"].startswith("0001"), r["at"]))
        if not kept:
            out[name] = {**out[name], "result": "CANCELLED"}
    return out


def ci(p, pr: dict) -> tuple[str, list[str]]:
    """必要檢查：("green"|"red"|"pending"|"missing", 說明)。"""
    found = latest_checks(pr.get("statusCheckRollup"))
    notes, worst = [], "green"
    rank = {"green": 0, "missing": 1, "pending": 2, "red": 3}
    for name in p["review"]["required_checks"]:
        c = found.get(name)
        state = "missing" if c is None else {"SUCCESS": "green", "PENDING": "pending"}.get(c["result"], "red")
        if state != "green":
            notes.append(f"{name} {c['result'].lower() if c else '沒有結果'}")
        if rank[state] > rank[worst]:
            worst = state
    return worst, notes


def last_review(p, pr: dict) -> dict | None:
    found = [c for c in pr["comments"] if talk.is_type(p, c.get("body"), "review") and talk.official(p, c)]
    if not found:
        return None
    text = first_line(found[-1]["body"])
    head = HEAD.search(text)
    must = re.search(re.escape(p.text("must_fix")).replace(r"\{count\}", r"([1-9]\d*)"), text)
    return {"url": found[-1].get("url") or "", "body": found[-1]["body"], "head": head[1] if head else "",
            "mergeable": p.text("mergeable") in text and not must, "must": int(must[1]) if must else 0}


def only_base_merges(p, reviewed: str, head: str, base: str) -> bool | None:
    """reviewed 之後只有 GitHub update-branch 併入 PR 目標分支 base 的 merge commit；本機沒有 commit 時 None。

    committer 是 GitHub 這件事本機也寫得出來，所以另外自己重做一次合併，內容要一模一樣。"""
    if head.startswith(reviewed):
        return True
    if not (has_commit(p, reviewed) and has_commit(p, head)):
        return None
    if not is_ancestor(p, reviewed, head):
        return False
    log = git(p, "log", "--first-parent", "--format=%P|%T|%cn|%ce", f"{reviewed}..{head}", check=False)
    for text in log.splitlines():
        parents, tree, who = text.split("|", 2)
        if len(parents.split()) != 2 or who != GITHUB or not is_ancestor(p, parents.split()[1], f"{p['remote']}/{base}"):
            return False
        if git(p, "merge-tree", "--write-tree", *parents.split(), check=False) != tree:  # 有衝突、內容多改，或 git 舊於 2.38
            return False
    return bool(log)


def _local(trees: list[Worktree], fits) -> str:
    for w in trees:
        if w.dirty is None:
            return f"讀不了 {w.path} 的 git status"
        if w.dirty:
            return "工作樹有沒 commit 的改動"
        if not fits(w.head):
            return f"本機 HEAD {w.head[:7]} 不是判定的 head"
    return ""


def _external(p, thread: dict, trees: list[Worktree], now: float) -> tuple[str, bool] | None:
    """(原因, 成立)；沒有宣告是 None。宣告一定要有 head 與期限。外人的留言不算。"""
    said = [c for c in thread["comments"] if talk.trusted(p, c)]
    prefix = p.text("external_wait")
    rx = re.compile(r"\s*" + re.escape(prefix).replace("：", "[：:]"))
    at = next((i for i in range(len(said) - 1, -1, -1) if rx.match(said[i].get("body") or "")), None)
    if at is None:
        return None
    text = first_line(said[at]["body"])
    head = HEAD.search(text)
    due = re.search(re.escape(p.text("external_due")) + r" ?(\d{4}-\d{2}-\d{2} \d{2}:\d{2})", text)
    if not head or not due:
        return "等外部宣告沒有 head 或期限", False
    for c in said[at + 1:]:
        if talk.is_type(p, c.get("body"), "question") or (talk.is_type(p, c.get("body"), "report") and not talk.marked(p, c.get("body"))):
            return "等外部宣告後又有提問或回報", False
    try:
        when = datetime.strptime(due[1], "%Y-%m-%d %H:%M").replace(tzinfo=p.tz)
    except ValueError:
        return "等外部的期限讀不懂", False
    if now > when.timestamp():
        return f"等外部已過期限 {due[1]}", False
    if why := _local(trees, lambda h: h.startswith(head[1])):
        return f"等外部宣告失效：{why}", False
    return f"等外部（期限 {due[1]}）", True


def judge(p, snap, issue: int, trees: list[Worktree], now: float) -> Verdict:
    def v(counted, state, reason):
        return Verdict(issue, counted, state, reason, trees)

    if snap.problem:
        return v(True, "unknown", f"判定不了（{snap.problem}）")
    if away := next((w for w in trees if not re.match(rf"task/{issue}(?:-|$)", w.branch)), None):
        return v(True, "developing", f"開發中，在別的分支 {away.branch or 'detached ' + away.head[:7]}")
    branches = {w.branch for w in trees}
    prs = [r for r in snap.rows("prs") if r.get("headRefName") in branches]
    thread = next((t for t in snap.rows("issues") if t["number"] == issue), None)
    reason, state = "", "developing"
    for pr in prs:
        name = f"PR #{pr['number']}"
        ci_state, notes = ci(p, pr)
        review = last_review(p, pr)
        mine = [w for w in trees if w.branch == pr["headRefName"]]
        if ci_state == "red":
            reason, state = f"CI 紅（{name}：{'、'.join(notes)}）", "ci-red"
        elif review is None and not pr["comments_complete"]:
            reason, state = f"判定不了（{name} 的留言未查完）", "unknown"
        elif review is None:
            reason, state = f"review 中（{name}）", "review"
        elif not review["mergeable"]:
            reason, state = f"有必修 {review['must']} 項（{name}）", "must-fix"
        elif not review["head"]:
            reason, state = f"判定不了（{name} 的 review 沒寫 head）", "unknown"
        elif (same := only_base_merges(p, review["head"], pr["headRefOid"], pr.get("baseRefName") or p["base_branch"])) is not True:
            reason, state = (f"判定不了（本機沒有 {name} 的 commit，先 git fetch）", "unknown") if same is None else (f"review 後有新 commit（{name}）", "review")
        elif why := _local(mine, lambda h: h == pr["headRefOid"] or (has_commit(p, h) and is_ancestor(p, h, pr["headRefOid"]))):
            reason, state = f"{why}（{name}）", "developing"
        if reason:
            break
    if prs and not reason:
        return v(False, "merge-only", f"只等合併（{'、'.join('PR #%d' % r['number'] for r in prs)}）")
    if not prs:
        if not snap.complete("prs"):
            return v(True, "unknown", "判定不了（open PR 未查完）")
        if merged := next((r for r in snap.rows("merged") if r.get("headRefName") in branches), None):
            return v(False, "closing", f"已合併，等結案（PR #{merged['number']}）")
        if thread is None and snap.complete("issues"):
            return v(False, "closing", "Issue 已關，等結案")
    if thread is None:
        return v(True, "unknown", f"判定不了（沒讀到 Issue #{issue}）")
    if found := _external(p, thread, trees, now):
        return v(not found[1], "external" if found[1] else state, found[0])
    if not thread["comments_complete"] and not reason:
        return v(True, "unknown", f"判定不了（#{issue} 的留言未查完）")
    return v(True, state, reason or "開發中（沒有 PR）")


def waits(p, item: dict, opened: set[int] | None) -> list[str]:
    """待辦在等什麼：GitHub blocked-by，與本文「依賴的任務／資料：」裡「#n …合併／完成／結案／驗收後」。"""
    out = []
    blocked = item.get("blockedBy")
    nodes = blocked.get("nodes", []) if isinstance(blocked, dict) else blocked or []
    out += [f"#{b['number']}（blocked-by）" for b in nodes if (b.get("state") or "OPEN").upper() == "OPEN"]
    if isinstance(blocked, dict) and blocked.get("totalCount", 0) > len(nodes):
        out.append("blocked-by 未查完")
    for text in (item.get("body") or "").splitlines():
        m = re.search(re.escape(p.text("dependency_field")).replace("：", "[：:]") + "(.*)", text)
        for sentence in re.split(r"[。；;]", m[1]) if m else ():
            if "（外部）" in sentence or "(外部)" in sentence:
                out.append("外部：" + one_line(sentence, 60))
            ends = [i for i, ch in enumerate(sentence) if ch == "後"]
            for ref in re.finditer(r"#(\d+)", sentence):
                n = int(ref[1])
                if n != item["number"] and any(any(w in sentence[ref.end():e] for w in p.text("dependency_words")) for e in ends if e > ref.end()):
                    if opened is None:
                        out.append(f"#{n}（open 與否未查完）")
                    elif n in opened:
                        out.append(f"#{n}（本文）")
    return list(dict.fromkeys(out))


def quiet(p, now: float) -> list | None:
    when = datetime.fromtimestamp(now, p.tz)
    return next((w for w in p["environment"]["dispatch_quiet_windows"] if w[0] <= f"{when:%H:%M}" < w[1]), None)


@dataclass
class Report:
    verdicts: list
    used: int
    free: int | None  # None 是未查完，不判定空額
    ready: list
    waiting: list
    notes: list
    research_open: int | None


def report(p, snap, now: float) -> Report:
    verdicts = [judge(p, snap, n, trees, now) for n, trees in sorted(tasks(p).items())]
    used = sum(v.counted for v in verdicts)
    if snap.problem:
        return Report(verdicts, used, None, [], [], [snap.problem], None)
    notes, ready, waiting = [], [], []
    issues = {t["number"]: t for t in snap.rows("issues")}
    opened = set(issues) | {t["number"] for t in snap.rows("prs")} if snap.complete("issues") and snap.complete("prs") else None
    if p["project_number"]:
        if not snap.complete("board"):
            notes.append("看板待辦未查完")
        order = [i["content"]["number"] for i in snap.doc.get("board", [])
                 if i.get("status") == p.text("board_todo") and isinstance((i.get("content") or {}).get("number"), int)]
    else:  # 沒有看板時，沒有 worktree 的 open 任務單照單號排
        order = sorted(issues)
        if not snap.complete("issues"):
            notes.append("open Issue 未查完")
    busy = {v.issue for v in verdicts}
    for n in order:
        item = issues.get(n)
        if item is None:
            if opened is None:
                notes.append(f"#{n} 沒讀到")
            continue
        if n in busy or not (item.get("title") or "").startswith(p.text("task_title")):
            continue
        why = waits(p, item, opened)
        (waiting if why else ready).append((n, item.get("title") or "", why))
    label = p["research"]["label"]
    count = sum(any((l.get("name") if isinstance(l, dict) else l) == label for l in t.get("labels") or []) for t in issues.values())
    return Report(verdicts, used, max(0, p["slots"] - used), ready, waiting, notes, count if snap.complete("issues") else None)


def lines(p, r: Report) -> list[str]:
    counted = "、".join(f"#{v.issue}" for v in r.verdicts if v.counted) or "無"
    free = "、".join(f"#{v.issue}" for v in r.verdicts if not v.counted) or "無"
    out = [f"名額：已用 {r.used}／{p['slots']}（算：{counted}；不算：{free}）" + ("，未查完" if r.free is None else "")]
    out += [f"  #{v.issue} {'算' if v.counted else '不算'}：{v.reason}" for v in r.verdicts]
    out += [f"  待辦 #{n} {one_line(t, 50)}" for n, t, _ in r.ready[:3]]
    out += [f"  待辦 #{n} 有依賴，等 {'、'.join(w)}" for n, _, w in r.waiting[:3]]
    return out + [f"  未查完：{n}" for n in r.notes]
