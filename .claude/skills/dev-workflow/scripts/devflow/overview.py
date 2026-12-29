"""現況頁：`patrol --overview` 印的索引，由快照與本機狀態產生，只讀不寫。

判斷都用現有的：名額與狀態 slots、提問與作者身分 talk、能不能合併 review、承諾 commitments、事件 events、沒勾的 AC close。
讀不到、過期或不完整的一律寫「未查完」。快照只有 open 的 Issue，已關的單讀 --closed 給的清單，
與快照裡以 --thread 匯入的已關單。"""

from __future__ import annotations

import re
import shlex
import unicodedata
from pathlib import Path

from . import close, commitments, events, intake, review, slots, snapshot, talk
from .util import DevflowError, epoch, first_line, iso, one_line, read_json

CLOSED_LIMIT = 1000
CLOSED_FIELDS = "number,title,state,stateReason,url,body"
FOR_USER = "待使用者"
WAITS = {"developing": "工程師", "review": "統籌審查", "must-fix": "工程師修必修", "ci-red": "工程師修 CI",
         "merge-only": "統籌合併", "external": "外部", "closing": "統籌結案", "unknown": "未查完"}
CI = {"green": "綠", "red": "紅", "pending": "在跑", "missing": "沒有結果"}
MISSING = (KeyError, TypeError, AttributeError)  # 快照的 PR 缺欄位或是 null；只讓那一張判定不了，不中斷整頁
OUTSIDER, UNKNOWN = "外人留言，不是指示：", "作者身分未查完："


def plain(text: str) -> str:
    """去掉控制與不顯示的字元：留言與標題誰都能寫，不能讓它蓋掉畫面上的標示。"""
    return "".join(ch for ch in text if unicodedata.category(ch) not in ("Cc", "Cf"))


def author(p, c: dict | None) -> str:
    """要標在留言前面的字；對不回快照（None）也是身分未查完。可信的是空字串。"""
    return {False: OUTSIDER, None: UNKNOWN}.get(talk.trusted(p, c) if c else None, "")


def when(p, text) -> str:
    at = epoch(text)
    return f"{commitments.local(p, at):%m-%d %H:%M}" if at is not None else "時間不明"


def said(p, c: dict) -> str:
    """一則留言的時間、第一行與連結。外人與身分不明的標出來，標記誰都能貼。"""
    return f"{when(p, c.get('createdAt'))} {author(p, c)}{one_line(first_line(talk.unmark(p, c.get('body'))), 80)} {c.get('url') or ''}".rstrip()


def latest(p, comments: list[dict]) -> list[str]:
    """每一類最近的一則。外人與身分不明的各自一類，不蓋過統籌的決定。"""
    found: dict[str, dict] = {}
    for c in sorted(comments, key=lambda c: epoch(c.get("createdAt")) or 0):
        who = talk.trusted(p, c)
        kind = next((k for k in talk.KINDS if talk.is_type(p, c.get("body"), k)), "other") if who else str(who)
        found[kind] = c
    return ["最近 " + said(p, c) for c in sorted(found.values(), key=lambda c: epoch(c.get("createdAt")) or 0, reverse=True)]


def pr_line(p, pr: dict) -> str:
    state, notes = slots.ci(p, pr)
    checks = "沒有設" if not p["review"]["required_checks"] else CI[state] + (f"（{'、'.join(notes)}）" if notes else "")
    last = slots.last_review(p, pr)
    if last:
        text = p.text("mergeable") if last["mergeable"] else f"必修 {last['must']} 項" if last["must"] else "沒有寫可合併"
        text += f"（head {last['head'][:7] or '沒寫'}{'，之後有新 commit' if moved(pr, last) else ''}{'' if pr['comments_complete'] else '，留言未查完'}）"
    else:
        text = "還沒有" if pr["comments_complete"] else "未查完"
    merged = (pr.get("state") or "").upper() == "MERGED"
    more = "已合併" if merged else "、".join(filter(None, ["draft" if pr.get("isDraft") else "", pr.get("mergeStateStatus") or ""]))
    return f"PR #{pr['number']} {more}｜必要檢查 {checks}｜review {text}｜{pr.get('url') or ''}"


def moved(pr: dict, last: dict | None) -> bool:
    return bool(last and last["head"]) and not (pr.get("headRefOid") or "").startswith(last["head"])


def blockers(p, snap, prs: list[dict]) -> list[str]:
    """merge-check 會擋的；判定不了也算。"""
    out = []
    for pr in prs:
        try:
            out += review.merge_problems(p, snap, pr, False)[0]
        except DevflowError as e:
            out.append(f"判定不了（{e}）")
        except MISSING:
            out.append(f"判定不了（快照的 PR #{pr['number']} 缺欄位，重新匯入）")
    return out


def judge(p, snap, n: int, pr: dict, now: float) -> slots.Verdict:
    """本機沒有 worktree 的單：以 PR 自己的 head 判定。"""
    trees = [slots.Worktree("", pr.get("headRefOid") or "", pr["headRefName"], False)]
    try:
        return slots.judge(p, snap, n, trees, now)
    except MISSING:
        return slots.Verdict(n, True, "unknown", f"判定不了（快照的 PR #{pr['number']} 缺欄位，重新匯入）", trees)


def waiting_for(p, snap, state: str, prs: list[dict], asked: bool) -> str:
    """這張單現在等誰。"""
    if asked:
        return "統籌回覆提問"
    if state in ("review", "merge-only"):
        if any((r.get("mergeStateStatus") or "") == "DIRTY" for r in prs):
            return "工程師解衝突"
        if any(r.get("isDraft") for r in prs):
            return "工程師（PR 還是 draft）"
        if any(slots.ci(p, r)[0] != "green" for r in prs):
            return "CI" if state == "merge-only" else "CI 與統籌審查"
    if state == "merge-only" and (stop := blockers(p, snap, prs)):
        why, command, _ = stop[0].partition("：gh ")  # 截斷的寫入命令會少掉 HEAD 核對，不印
        return f"統籌處理 merge-check 會擋的 {len(stop)} 項：{one_line(why, 60)}" + ("（完整命令跑 merge-check）" if command else "")
    if state == "must-fix" and any(moved(r, slots.last_review(p, r)) for r in prs):
        return "工程師修必修；review 後已有新 commit，可能在等複審"
    return WAITS[state]


def sessions(logs) -> tuple[dict[int, dict], list[str]]:
    """每張單最近的工程師 session。"""
    out: dict[int, dict] = {}
    notes = []
    for path in sorted((logs / "sessions").glob("*.json")):
        try:
            doc = read_json(path, "session 狀態")
        except DevflowError as e:
            notes.append(f"未查完：{e}")
            continue
        if not isinstance(doc, dict) or not isinstance(doc.get("issue"), int):
            notes.append(f"未查完：session 狀態讀不懂：{path}")
        elif (epoch(doc.get("at")) or 0) >= (epoch(out.get(doc["issue"], {}).get("at")) or 0):
            out[doc["issue"]] = doc
    return out, notes


def tree_line(w) -> str:
    dirty = {None: "git status 讀不了", True: "有沒 commit 的改動", False: "乾淨"}[w.dirty]
    return f"worktree {w.path}｜{w.branch or 'detached'}｜HEAD {w.head[:7]}｜{dirty}"


def progress(body) -> str:
    ticks = intake.ac(body or "")
    return f"｜AC 已勾 {sum(ticks.values())}／{len(ticks)}" if ticks else ""


def tickets(p, snap, r, logs, questions: list[dict], now: float) -> tuple[list[str], set[int], list[str]]:
    """(進行中的單, 列過的單號, 未查完的原因)。進行中是有 worktree 或有 open PR 的單；沒有單號的 PR 自己一段。"""
    out, notes = [], []
    states, notes_ = sessions(logs)
    notes += notes_
    verdicts = {v.issue: v for v in r.verdicts}
    opened, merged = ([], []) if snap.problem else (snap.rows("prs"), snap.rows("merged"))

    def number(pr: dict) -> int | None:
        name = pr.get("headRefName") or ""
        own = next((v.issue for v in r.verdicts if name in {w.branch for w in v.worktrees}), None)
        m = re.match(r"task/(\d+)(?:-|$)", name)
        return own if own is not None else int(m[1]) if m else None

    for pr in opened:
        n = number(pr)
        if n is not None and n not in verdicts:
            verdicts[n] = judge(p, snap, n, pr, now)
    asked = {q["number"] for q in questions if author(p, q["comment"]) != OUTSIDER}
    ready = {n for n, _, _ in r.ready}
    for n, v in sorted(verdicts.items()):
        thread = None if snap.problem else snap.thread(n)
        prs = [x for x in opened if number(x) == n]
        done = [x for x in merged if number(x) == n]
        who = waiting_for(p, snap, v.state, prs, bool(asked & {n, *(x["number"] for x in prs)}))
        title = one_line(thread.get("title"), 50) if thread else "（標題未查完）" if snap.problem or not snap.complete("issues") else "（不在 open 的 Issue）"
        out.append(f"#{n} {title}｜等：{who}｜{v.reason}" + (progress(thread.get("body")) if thread else "")
                   + (f"｜有 {len(prs)} 個 open PR，這行只反映其中一個" if len(prs) > 1 else ""))
        if snap.problem:
            out.append("  PR、必要檢查、留言：未查完")
        else:
            out += ["  " + pr_line(p, x) for x in prs + done]
            if not prs and not done:
                out.append("  PR 沒有" if snap.complete("prs") and snap.complete("merged") else "  PR 未查完")
        real = [w for w in v.worktrees if w.path]
        out += ["  " + tree_line(w) for w in real] or ["  worktree 本機沒有"]
        if n in ready:  # slots.report 只看 worktree，巡邏會叫人派這張
            out.append("  本機沒有 worktree，巡邏會把它算成可派，不要重派")
        if s := states.get(n):
            quiet = "，這回合沒有留言" if s.get("state") == "stopped" and not s.get("commented") else ""
            out.append(f"  工程師 session {str(s.get('session_id'))[:8]} {s.get('state')}（{when(p, s.get('at'))}{quiet}）"
                       + (f"：{one_line(s['message'], 60)}" if s.get("message") else ""))
        if not snap.problem:
            read = [t for t in (thread, *prs, *done) if t]
            short = [f"#{t['number']}" for t in read if not t["comments_complete"]] + ([] if thread else [f"#{n}"])
            out += ["  " + x for x in latest(p, [c for t in read for c in t["comments"]])]
            if short:
                out.append(f"  留言未查完（{'、'.join(short)}），上面可能不是最近的")
                notes += [f"未查完：{x} 的留言" for x in short]
            elif not any(t["comments"] for t in read):
                out.append("  沒有留言")
    for pr in (x for x in opened if number(x) is None):
        out += [f"{one_line(pr.get('title'), 50)}（沒有任務單號的 PR）", "  " + pr_line(p, pr)]
        out += ["  " + x for x in latest(p, pr["comments"])]
        if not pr["comments_complete"]:
            out.append(f"  留言未查完（#{pr['number']}），上面可能不是最近的")
    return out, set(verdicts), notes


def closed_command(p) -> str:
    return shlex.join(["gh", "issue", "list", "--repo", p["github_repo"], "--state", "closed", "--limit", str(CLOSED_LIMIT),
                       "--json", CLOSED_FIELDS])


def read_closed(p, path: str | None, now: float) -> tuple[list[dict], str]:
    """(清單, 未查完的原因)。讀不到不中斷巡邏，也不改離開碼。"""
    if not path:
        return [], "沒有清單"
    try:
        rows = read_json(Path(path), "--closed ")
        at = Path(path).stat().st_mtime
    except (DevflowError, OSError) as e:
        return [], str(e)
    if not isinstance(rows, list) or not all(isinstance(t, dict) and isinstance(t.get("number"), int) and isinstance(t.get("body"), str)
                                             and str(t.get("state")).upper() == "CLOSED" for t in rows):
        return [], "--closed 不是下面那個命令的輸出"
    if any(str(t.get("url")).lower() != f"https://github.com/{p['github_repo']}/issues/{t['number']}".lower() for t in rows):
        return [], f"--closed 有不是 {p['github_repo']} 的單"
    if age := snapshot.Snapshot({"fetched_at": iso(at)}, now, p["snapshot_max_age_minutes"]).problem:
        return rows, age.replace("快照", "清單", 1)
    return rows, f"清單到了上限 {CLOSED_LIMIT} 張，更早的沒讀到" if len(rows) >= CLOSED_LIMIT else ""


def left_open(p, snap, book, path: str | None, now: float) -> tuple[list[str], list[str]]:
    """(已關、有 AC 沒勾也沒承諾的單, 未查完的原因)。"""
    rows, why = read_closed(p, path, now)
    found = {} if snap.problem else {t["number"]: t for t in snap.doc.get("threads", [])
                                     if "headRefName" not in t and (t.get("state") or "").upper() == "CLOSED"}
    found.update({t["number"]: t for t in rows})
    again = set() if snap.problem else {t["number"] for t in snap.rows("issues")}
    out = []
    for n, t in sorted(found.items(), reverse=True):
        if n in again:
            continue
        body = t.get("body") or ""
        left = close.uncovered(p, body, [c["text"] for c in book.open if c["issue"] == n])
        odd = [i for i, ticked in intake.ac(body).items() if not ticked and i not in intake.open_ac(p, body)]
        parts = [f"{'、'.join(f'AC-{i}' for i in left)} 沒勾，也沒有承諾"] if left else []
        parts += [f"{'、'.join(f'AC-{i}' for i in odd)} 沒勾，寫法不是「- [ ] AC-{odd[0]}」，沒有核對承諾"] if odd else []
        if parts:
            reason = str(t.get("stateReason") or "").upper()
            tail = f"（關閉原因 {reason}）" if reason not in ("", "COMPLETED") else ""
            out.append(f"#{n} {one_line(t.get('title'), 50)}{tail}：{'；'.join(parts)} {t.get('url') or ''}")
    if not out and not why:
        out = [f"沒有（讀了 {len(found)} 張）"]
    return out, [f"未查完：已關的單（{why}）。跑 {closed_command(p)} 存成檔，再加 --closed <檔>"] if why else []


def governance(p, snap) -> list[str]:
    """治理單的待辦：本文沒勾的項目與寫「待使用者」的地方，加上還沒有決定連到的「待使用者」留言。"""
    n = p["governance_issue"]
    t = snap.thread(n) if n and not snap.problem else None
    if t is None:
        return []
    out, body = [], re.sub(r"<!--.*?-->", "", t.get("body") or "", flags=re.S)
    level = 0  # 在標題含「待使用者」的那一段裡時，是那個標題的層級
    for text in body.splitlines():
        if m := re.match(r"\s{0,3}(#+)\s", text):
            if not level or len(m[1]) <= level:
                level = len(m[1]) if FOR_USER in text else 0
        elif text.strip() and (level or FOR_USER in text or re.match(r"\s*[-*]\s+\[ \]\s", text)):
            out.append("本文：" + one_line(text, 100))
    trusted = [c for c in t["comments"] if talk.trusted(p, c)]
    for i, c in enumerate(trusted):
        if FOR_USER not in (c.get("body") or ""):
            continue
        mine = set(talk.LINK.findall(c.get("url") or ""))
        if not any(talk.is_type(p, x.get("body"), "decision") and mine & set(talk.LINK.findall(x["body"])) for x in trusted[i + 1:]):
            out.append(f"留言（{FOR_USER}）：{said(p, c)}")
    return out + latest(p, t["comments"])


def queue(p, snap, q, source: dict[str, dict]) -> tuple[list[str], list[str]]:
    """(未處理的事件, 未查完的原因)。急件與立即逐個列，其餘只給數量。只讀佇列，不列成「看過」，也不動游標。
    佇列沒有記作者身分，留言事件用連結對回快照的留言。"""
    out, later = [], 0
    for e in q.pending():
        tier, text = e.get("tier", events.NOW), e["summary"]
        if tier == events.BATCH:
            later += 1
            continue
        if e["kind"] == "comment" and not text.startswith(OUTSIDER):
            text = author(p, source.get(e.get("url"))) + text
        out.append(f"{events.LABEL[tier]} [{e['seq']}] {e['ref']} {one_line(text, 80)} {e.get('url') or ''}".rstrip())
    if later:
        out.append(f"{'另有 ' if out else ''}{events.LABEL[events.BATCH]}的 {later} 個，用 devflow.py events list 看")
    notes = [f"未查完：事件檔有 {len(q.bad)} 列讀不懂"] if q.bad else []
    seen = epoch(q.state.get("snapshot_at"))
    if seen is None:
        notes.append("未查完：還沒跑過 events poll，新留言與 CI 不在事件裡")
    elif snap.problem or seen < snap.at:
        notes.append(f"未查完：事件只收到 {when(p, q.state['snapshot_at'])} 的快照，匯入新快照後跑 events poll")
    return out, notes


def page(p, snap, r, book, q, logs, now: float, asked, promised, unsynced, closed) -> list[str]:
    """整頁。前面是要處理的，後面是各張單。asked、promised、unsynced 是巡邏已算好的 (列, 未查完的原因)。"""
    lost = [f"未查完：{snap.problem}。GitHub 上的提問、PR、留言、治理單都沒有判定"] if snap.problem else []
    threads = [] if snap.problem else [*snap.doc.get("threads", []), *(t for k in ("merged", "issues", "prs") for t in snap.rows(k))]
    source = {c["url"]: c for t in threads for c in t["comments"] if c.get("url")}
    questions = [{**x, "comment": source.get(x["url"]) or {"url": x["url"], "createdAt": x["at"], "body": p.text("question")}} for x in asked[0]]
    unknown = {c["url"] for c in source.values() if author(p, c) == UNKNOWN}
    missed = [UNKNOWN + x if x.rsplit(" ", 1)[-1] in unknown else x for x in unsynced[0]]
    work, listed, n1 = tickets(p, snap, r, logs, questions, now)
    late, n2 = left_open(p, snap, book, closed, now)
    todo, n3 = queue(p, snap, q, source)
    known = commitments.closed_numbers(snap)
    blind = sum(any(book.holds(x, known) is None for x in c.get("after", [])) for c in book.open)
    n4 = [f"未查完：{blind} 則承諾的 --after"] if blind else []
    rest = [] if snap.problem else [t["number"] for t in snap.rows("issues") if t["number"] not in listed | {n for n, _, _ in r.ready + r.waiting}
                                    and t["number"] != p["governance_issue"]]
    lost += asked[1] + promised[1] + unsynced[1] + [f"未查完：{x}" for x in r.notes if x != snap.problem] + n1 + n2 + n3 + n4

    def part(title: str, rows: list[str], unread: bool, count: int | None = None) -> list[str]:
        head = f"## {title}" + (f" {count} 則" if count else "")
        return [head, *(rows or ["未查完" if unread else "沒有"])]

    stamp = "" if snap.at is None else f"快照 {when(p, snap.doc.get('fetched_at'))}；"
    blank = bool(snap.problem)
    out = [f"# 現況頁（{stamp}只是索引，對某張單動作前先讀它的原文）"]
    out += ["## 未查完", *dict.fromkeys(x.removeprefix("未查完：") for x in lost)] if lost else []
    out += part("未回覆的提問", [f"#{x['number']} {said(p, x['comment'])}" for x in questions], blank or bool(asked[1]), len(questions))
    out += part("未兌現的承諾", commitments.listing(p, book, now, known), False, len(book.open))
    out += part("沒登記的承諾", promised[0], blank or bool(promised[1]), len(promised[0]))
    out += part("進行中的單", work, not snap.complete("prs"))
    out += part("未處理的事件", todo, bool(n3), len(q.pending()))
    if gov := p["governance_issue"]:
        out += part(f"治理單 #{gov}", missed + governance(p, snap), blank or bool(unsynced[1]))
    out += part("已關但 AC 沒收齊的單", late, bool(n2))
    out += ["## 還沒開始的單", slots.lines(p, r)[0]]
    out += [f"可派 #{n} {one_line(t, 50)}" for n, t, _ in r.ready if n not in listed]
    out += [f"有依賴 #{n} {one_line(t, 50)}，等 {'、'.join(w)}" for n, t, w in r.waiting if n not in listed]
    out += [f"其他 open 的單：{'、'.join(f'#{n}' for n in sorted(rest))}"] if rest else []
    return [plain(x) for x in out]
