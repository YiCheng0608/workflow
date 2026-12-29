"""PR 本文檢查、審查規模、合併關卡。CI 與合併鎖在目前的 HEAD；審查可以沿用到只多了 update-branch 的 HEAD。"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

from . import coordinator, dispatch, intake, slots, snapshot, talk
from .util import OK, REFUSED, USAGE, DevflowError, append_lines, by_hand, iso, read_text, remind

CLOSES = re.compile(r"\bcloses\s+#(\d+)\b", re.I)
CLOSING = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?[ \t]+#\d+", re.I)
AC_ITEM = re.compile(r"^(\s*)(?:[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+)?(?:\*\*|__)?AC-?(\d+)\b(.*)$")
FILLER = re.compile(r"[\s*_~`:：/／|、,，.。()（）\-–—]+")
IMAGE = re.compile(r"!\[[^\]]*\]\([^)]+\)|<img\b|pr-assets", re.I)
HOLLOW = re.compile(r"(?:已?通過|完成|OK|pass(?:ed)?|done|沒問題|正常)+", re.I)


def memory(p) -> re.Pattern:
    return re.compile(rf"^(\s*)[-*+]\s+(?:\*\*)?{re.escape(p.text('memory_field'))}(?:\*\*)?\s*[:：](.*)$")


def _follow(lines: list[str], i: int, indent: int) -> list[str]:
    out = []
    for text in lines[i + 1:]:
        if text.strip() and (len(text) - len(text.lstrip()) <= indent or AC_ITEM.match(text)):
            break
        out.append(text)
    return out


def ac_results(p, body: str) -> dict[str, str] | None:
    lines = body.splitlines()
    title = re.compile(r"\s*(?:[-*+]\s+(?:\[[ xX]\]\s+)?)?(?:#{1,6}\s+)?(?:\*\*)?" + re.escape(p.text("ac_results")))
    start = next((i for i, l in enumerate(lines) if title.match(l)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if re.match(r" {0,3}#{1,6}\s", lines[i])), len(lines))
    part, out = lines[start + 1:end], {}
    for i, text in enumerate(part):
        if m := AC_ITEM.match(text):
            out[m[2]] = FILLER.sub("", "\n".join([m[3], *_follow(part, i, len(m[1]))]))
    return out


def hollow(results: dict[str, str] | None) -> list[str]:
    return [f"AC-{n} 只寫「{x}」不算，要命令與輸出、查詢結果或連結" for n, x in (results or {}).items() if HOLLOW.fullmatch(x)]


def pr_reminders(p, body: str) -> list[str]:
    """stock-lab 由統籌 review 擋的證據內容：預設只提醒，嚴格模式改由 pr_problems 擋。"""
    return [] if p["strict"] else hollow(ac_results(p, re.sub(r"<!--.*?-->", "", body, flags=re.S)))


def pr_problems(p, body: str, paths: list[str], labels: list[str], commits: dict[str, str]) -> list[str]:
    """規則 a～g，字母與 stock-lab 的 checks.py pr 對應。"""
    r = p["review"]
    out = [f"g：{x}" for x in talk.outbound(p, body)]
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
    level, _ = intake.triage(p, paths)
    formal = level < 3
    if formal and not CLOSES.search(body):
        out.append("a：改到產品或高風險路徑，本文要有 Closes #<issue>")
    results = ac_results(p, body)
    if results is None:
        if formal:
            out.append("b：本文沒有「" + p.text("ac_results") + "」")
    else:
        if formal and not results:
            out.append("b：「" + p.text("ac_results") + "」沒有列 AC-<n>")
        for n, text in results.items():
            if not text:
                out.append(f"b：AC-{n} 沒有結果")
        if p["strict"]:
            out += [f"b：{x}" for x in hollow(results)]
    shots = [x for x in paths if intake.matches(x, r["screenshot_paths"])]
    if shots and not IMAGE.search(body):
        out.append(f"c：{shots[0]} 要附截圖")
    risky = [x for x in paths if intake.matches(x, r["high_risk_paths"])]
    if risky and r["independent_review_label"] not in labels:
        out.append(f"d：改到高風險路徑 {'、'.join(risky[:3])}，要加 {r['independent_review_label']} label")
    for sha, text in commits.items():
        if m := CLOSING.search(text):
            out.append(f"e：commit {sha[:12]} 的訊息有會關 Issue 的字「{m[0]}」")
    if formal and r["stale_memory_field"]:
        lines = body.splitlines()
        i = next((i for i, l in enumerate(lines) if memory(p).match(l)), None)
        if i is None:
            out.append(f"f：缺「- {p.text('memory_field')}：」（沒有就寫「無」）")
        else:
            m = memory(p).match(lines[i])
            if not FILLER.sub("", "\n".join([m[2], *_follow(lines, i, len(m[1]))])):
                out.append(f"f：「{p.text('memory_field')}」是空的（沒有就寫「無」）")
    return out


def commits(p, base: str, head: str) -> dict[str, str]:
    out = {}
    for text in slots.git(p, "log", "--no-merges", "-z", "--format=%H%n%B", f"{base}..{head}").split("\0"):
        sha, _, message = text.strip("\n").partition("\n")
        if sha:
            out[sha] = message
    return out


def size(p, base: str, head: str, shots: int, since: str | None) -> tuple[int, int]:
    """(行數, 估計 token)；since 有值時只算上次審查後的非 merge commit。"""
    spec = ["--", ".", *(f":(exclude){x}" if "*" not in x or "/" in x else f":(exclude,glob)**/{x}" for x in p["review"]["diff_exclude"])]
    pick = ["log", "--format=", "--no-merges", "--first-parent", f"{since}..{head}"] if since else ["diff", f"{base}...{head}"]
    options = ["-M", "--diff-filter=d"]
    lines = sum(int(a) + int(b) for a, b in re.findall(r"^(\d+)\t(\d+)\t", slots.git(p, *pick, "--numstat", *options, *spec), re.M))
    text = slots.git(p, *pick, "-p", *options, *spec)
    return lines, int(len(text.encode("utf-8")) / 3.5) + 1600 * shots


def covers(p, pr: dict, reviewed: str) -> bool:
    """審過 reviewed 就等於審過目前的 HEAD：同一個，或（設定允許時）之後只有 update-branch 的 merge commit。"""
    head = pr["headRefOid"]
    if not reviewed or head.startswith(reviewed):
        return bool(reviewed)
    return p["review"]["allow_base_merge_after_review"] and bool(slots.only_base_merges(p, reviewed, head, pr["baseRefName"]))


def risk_evidence(p, pr: dict, risky: list[str]) -> list[str]:
    """高風險檔在還算數（covers）的審查留言裡，各要有「安全是因為 …；證明：…」。"""
    texts = [c["body"] for c in pr["comments"] if talk.trusted(p, c) and talk.is_type(p, c.get("body"), "review")
             and (m := slots.HEAD.search(c["body"].lstrip().splitlines()[0])) and covers(p, pr, m[1])]
    ok = re.compile(re.escape(p.text("safe_because")) + r"\s*[^\s<；;].*" + re.escape(p.text("proof")).replace("：", "[：:]") + r"\s*[^\s<]")
    rows = [l for t in texts for l in t.splitlines() if ok.search(l)]
    return [x for x in risky if not any(x in l for l in rows)]


def merge_problems(p, snap, pr: dict, fixes_base: bool) -> tuple[list[str], dict, list[str]]:
    """(會擋的, 證據, 人工核對的)"""
    out, base, head = [], pr.get("baseRefName") or "", pr.get("headRefOid") or ""
    facts = {"pr": pr["number"], "base": base, "head": head}
    if (pr.get("state") or "").upper() != "OPEN" or pr.get("isDraft"):
        out.append("PR 不是 open，或還是 draft")
    if base not in (p["base_branch"], *p["integration_branches"]):
        out.append(f"目標分支不收：{base}")
    if not pr["comments_complete"]:
        out.append("未查完：PR 留言沒讀完，或有留言看不出作者身分（authorAssociation）；用 gh pr view 重新取得再匯入")
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        return [*out, "快照沒有完整的 head SHA"], facts, []
    ref = f"{p['remote']}/{pr.get('headRefName')}"
    local = slots.git(p, "rev-parse", "--verify", "--quiet", f"refs/remotes/{ref}", check=False)
    if not slots.has_commit(p, head):
        return [*out, f"本機沒有 PR 的 HEAD {head[:7]}：先 git fetch {p['remote']} pull/{pr['number']}/head"], facts, []
    if local and local != head:
        out.append(f"快照的 HEAD {head[:7]} 和本機的 {ref} {local[:7]} 不同：重新 fetch 並匯入快照")
    state, notes = slots.ci(p, pr)
    checks = slots.latest_checks(pr.get("statusCheckRollup"))
    facts["checks"] = {n: checks[n] for n in p["review"]["required_checks"] if n in checks}
    if state != "green":
        out.append(f"HEAD {head[:7]} 的 CI 不是全綠：{'、'.join(notes)}")
    review = slots.last_review(p, pr)
    if not review:
        out.append("沒有統籌的審查留言（要有統籌標記，作者是這個 repo 的擁有者、成員或協作者）")
    elif not review["mergeable"]:
        out.append(f"最新審查不是「{p.text('mergeable')}」")
    elif not covers(p, pr, review["head"]):
        out.append(f"審查的是 {review['head'] or '沒寫 head'}，不是目前的 HEAD {head[:7]}，要重新審查")
    facts["review"] = review["url"] if review else ""
    facts["reviewed_head"] = review["head"] if review else ""
    base_ref = f"{p['remote']}/{base}"
    changed = intake.changed(p, base_ref, head)
    risky = [x for x in changed if intake.matches(x, p["review"]["high_risk_paths"])]
    notes = pr_reminders(p, pr.get("body") or "")
    if missing := risk_evidence(p, pr, risky):
        notes += by_hand(p, out, [f"高風險檔的審查留言沒有「安全是因為 …；證明：…」：{'、'.join(missing[:5])}。確認獨立審查做過再合併"])
    labels = [l.get("name") if isinstance(l, dict) else l for l in pr.get("labels") or []]
    out += [f"PR 檢查 {x}" for x in pr_problems(p, pr.get("body") or "", changed, labels, commits(p, base_ref, head))]
    merge = (pr.get("mergeStateStatus") or "UNKNOWN").upper()
    if merge == "DIRTY":
        out.append(f"和 {base} 有衝突（DIRTY），由 PR 作者在自己的分支解，解完要重新審查")
    elif merge == "BEHIND" or not slots.is_ancestor(p, base_ref, head):
        update = shlex.join(["gh", "api", "-X", "PUT", f"repos/{p['github_repo']}/pulls/{pr['number']}/update-branch", "-f", f"expected_head_sha={head}"])
        again = "" if p["review"]["allow_base_merge_after_review"] else "並在新 HEAD 複核"
        out.append(f"沒跟上 {base}：{update}，CI 重跑綠{again}後重新匯入快照再檢查")
    elif merge not in ("CLEAN", "UNSTABLE", "HAS_HOOKS"):
        out.append(f"GitHub 的合併狀態是 {merge}")
    for branch in dict.fromkeys((p["base_branch"], base)):
        ci, _ = dispatch.base_ci(p, snap, branch)
        if ci in ("red", "unread") and not (ci == "red" and fixes_base):
            out.append(f"{branch} 的 CI {'是紅的，先修主線' if ci == 'red' else '未查完'}")
        if ci == "none":
            notes.append(f"{branch} 還沒有 CI workflow，沒有主線 CI 可看；合併後先確認它第一次跑是綠的")
    return out, facts, notes


def cmd_pr(args) -> int:
    p = args.p()
    paths = intake.changed(p, args.base, args.head)
    labels = [x for x in args.labels.split(",") if x]
    body = read_text(Path(args.body_file), "PR 本文")
    found = pr_problems(p, body, paths, labels, commits(p, args.base, args.head)) if paths else ["沒有改動"]
    for text in found:
        print(f"- {text}")
    remind(pr_reminders(p, body))
    print(f"PR 檢查{'通過' if not found else '沒過'}（{len(paths)} 個檔）")
    if not found and p["project_number"] and p.env.get("GITHUB_ACTIONS") != "true":  # CI 用同一個命令，那裡沒有人要設看板
        for n in dict.fromkeys(CLOSES.findall(re.sub(r"<!--.*?-->", "", body, flags=re.S))):
            print(f"開 PR 後把看板的 #{n} 設「{p.text('board_merging')}」，並讀回")
    return REFUSED if found else OK


def cmd_size(args) -> int:
    p = args.p()
    if args.shots < 0:
        raise DevflowError("--shots 不能是負的", USAGE)
    lines, tokens = size(p, args.base or p.base_ref, args.head, args.shots, args.since)
    big = lines >= p["review"]["big_pr_lines"] or tokens >= p["review"]["big_pr_tokens"]
    risky = [x for x in intake.changed(p, args.base or p.base_ref, args.head) if intake.matches(x, p["review"]["high_risk_paths"])]
    who = "交獨立的審查代理，統籌逐項核對結果" if big or risky else "統籌行內審查"
    print(f"{lines} 行、約 {tokens} token：{who}" + (f"。高風險檔：{'、'.join(risky)}" if risky else ""))
    return OK


def cmd_merge(args) -> int:
    p = args.p()
    with coordinator.acting(p, args) as (logs, me):
        snap = snapshot.load(p, args.now).need()
        pr = snap.pr(args.pr)
        found, facts, notes = merge_problems(p, snap, pr, args.fixes_base_ci)
        if found:
            raise DevflowError(f"PR #{args.pr} 不能合併：\n- " + "\n- ".join(found))
        append_lines(logs / "merge-evidence.jsonl", [{**facts, "snapshot_at": iso(snap.at), "config": p.digest(), "at": iso(args.now), "by": me}])
        print(f"PR #{args.pr} 可合併：HEAD {facts['head']}，" + "、".join(f"{k} 綠（run {v['run']}）" for k, v in facts["checks"].items()))
        if not facts["head"].startswith(facts["reviewed_head"]):
            print(f"沿用 {facts['reviewed_head'][:12]} 的審查：之後只有 update-branch 併入 {facts['base']}")
        remind(notes)
        print("人工核對：AC 證據是否對得上、文件是否同步、測試是否涵蓋邊界")
        print(shlex.join(["gh", "pr", "merge", str(args.pr), "--repo", p["github_repo"], "--merge", "--match-head-commit", facts["head"]]))
    return OK


def register(sub) -> None:
    c = sub.add_parser("pr-check", help="PR 本文、label、commit 訊息；本機與 CI 用同一個命令")
    c.add_argument("--body-file", required=True)
    c.add_argument("--base", required=True, help="目標分支的 ref 或 SHA")
    c.add_argument("--head", default="HEAD")
    c.add_argument("--labels", default="", help="逗號分隔")
    c.set_defaults(run=cmd_pr)
    c = sub.add_parser("review-size", help="量 PR 大小，決定誰審")
    c.add_argument("--base")
    c.add_argument("--head", default="HEAD")
    c.add_argument("--since", help="上次審查的 HEAD：只量之後的增量")
    c.add_argument("--shots", type=int, default=0, help="PR 本文的截圖張數")
    c.set_defaults(run=cmd_size)
    c = sub.add_parser("merge-check", help="合併關卡：目前 HEAD 的 CI 與審查；過了才印合併命令")
    c.add_argument("pr", type=int)
    c.add_argument("--fixes-base-ci", action="store_true", help="這個 PR 就是修主線的紅")
    c.add_argument("--session")
    c.set_defaults(run=cmd_merge)
