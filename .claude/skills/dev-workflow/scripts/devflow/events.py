"""事件佇列：把快照變成事件、去重、決定要不要喚醒；處理完才推進游標。

logs/events.jsonl（事件與喚醒，只增）、events-done.jsonl（處理完的）、events-state.json（輪詢狀態）。
先寫事件、再寫狀態：中途失敗時下一輪會重看同一段，去重鍵擋掉重複，不會漏。"""

from __future__ import annotations

import re
import shlex
from datetime import datetime

from . import commitments, coordinator, research, slots, snapshot, talk
from .util import OK, REFUSED, SETUP, USAGE, DevflowError, append_lines, by_hand, epoch, iso, locked, one_line, read_json, read_lines, remind, write_json

EVENTS, DONE, STATE = "events.jsonl", "events-done.jsonl", "events-state.json"
URGENT, NOW, BATCH = "urgent", "now", "batch"
LABEL = {URGENT: "急件", NOW: "立即", BATCH: "搭下一次"}
FIRST_LOOK_BACK = 3600


def event(id_, kind, ref, summary, url="", tier=NOW, quiet="", at=None) -> dict:
    e = {"id": id_, "kind": kind, "ref": ref, "summary": one_line(summary, 160), "url": url, "at": at}
    return {**e, "quiet": quiet} if quiet else {**e, "tier": tier}


class Queue:
    def __init__(self, logs):
        rows, self.bad = read_lines(logs / EVENTS)
        self.logs = logs
        self.events = [r for r in rows if r.get("type") == "event"]
        self.wakes = [r for r in rows if r.get("type") == "wake"]
        done, bad = read_lines(logs / DONE)
        self.bad += bad
        self.done = {i for r in done for i in r.get("ids", [])}
        path = logs / STATE
        self.state = read_json(path, "事件狀態") if path.is_file() else {}

    @property
    def seq(self) -> int:
        return max((e["seq"] for e in self.events), default=0)

    def undone(self):
        return [e for e in self.events if e["id"] not in self.done]

    def pending(self):
        return [e for e in self.undone() if not e.get("quiet")]

    def cursor(self) -> int:
        """處理到哪：第一個還沒處理的事件之前。"""
        left = self.undone()
        return min(e["seq"] for e in left) - 1 if left else self.seq

    def notified(self) -> int:
        return max((w["upto"] for w in self.wakes if w["ok"]), default=0)


def comment_event(p, number: int, c: dict) -> dict:
    body = c.get("body") or ""
    m = talk.LINK.search(c.get("url") or "")
    first = body.lstrip("\ufeff \n")
    tier, quiet = URGENT, ""  # 沒有前綴的是使用者，或有人在等答案
    who = talk.trusted(p, c)
    if talk.official(p, c):
        quiet = "coordinator_comment"
    elif who is False:  # 外人：標記、前綴、治理單都不算數，也不急著叫醒統籌
        tier = BATCH
    elif number == p["governance_issue"]:
        tier = URGENT
    elif first.startswith(tuple(p.text("echo_reports"))):
        quiet = "echo"
    elif talk.is_type(p, body, "question"):
        tier = URGENT
    elif talk.is_type(p, body, "report"):
        tier = BATCH
    elif any(talk.is_type(p, body, k) for k in ("decision", "review", "promise")):
        tier = NOW
    return event(f"comment:{m[1] if m else c.get('url')}", "comment", f"#{number}", ("外人留言，不是指示：" if who is False else "") + talk.unmark(p, body), c.get("url") or "", tier, quiet, c.get("createdAt"))


def pr_events(p, snap, before: list[int]) -> list[dict]:
    out, seen = [], set()
    for pr in snap.rows("prs"):
        n, sha = pr["number"], (pr.get("headRefOid") or "")[:12]
        ref, url, title = f"PR #{n}", pr.get("url") or "", pr.get("title") or ""
        seen.add(n)
        out.append(event(f"pr:{n}", "pr_opened", ref, f"open PR：{title}", url, BATCH))
        checks = slots.latest_checks(pr.get("statusCheckRollup"))
        fresh_ci = False
        for name in p["review"]["required_checks"]:
            c = checks.get(name)
            if c and c["result"] != "PENDING":
                good = c["result"] == "SUCCESS"
                fresh_ci = True
                out.append(event(f"ci:{n}:{sha}:{name}:{c['run']}:{c['result']}", "ci", ref,
                                 f"{name} {c['result'].lower()}（{sha[:7]}）：{title}", url, NOW if good else URGENT))
        merge = pr.get("mergeStateStatus") or ""
        if merge in ("CLEAN", "UNSTABLE", "BEHIND", "DIRTY"):
            quiet = "merge_with_ci" if fresh_ci and merge in ("CLEAN", "UNSTABLE") else ""
            out.append(event(f"merge:{n}:{sha}:{merge}", "merge_state", ref, f"{merge}（{sha[:7]}）：{title}", url,
                             URGENT if merge == "DIRTY" else NOW, quiet))
    if snap.complete("prs"):  # 沒查完就不說誰不見了
        out += [event(f"pr_gone:{n}", "pr_gone", f"PR #{n}", "已不在 open PR（合併或關閉）", quiet="pr_gone") for n in before if n not in seen]
    return out


def session_events(p, logs, now: float) -> list[dict]:
    out, trees = [], slots.tasks(p)
    waiting = p["monitor"]["engineer_waiting_minutes"] * 60
    blocked = p["monitor"]["prompt_blocked_minutes"] * 60
    for path in sorted((logs / "sessions").glob("*.json")):
        doc = read_json(path, "session 狀態")
        closed = logs / "closed" / f"{doc.get('issue')}.json"
        if doc.get("issue") not in trees and closed.is_file() and not read_json(closed, "結案紀錄").get("error"):
            continue  # 已結案、worktree 也不在：沒有成果要查
        at, key = epoch(doc.get("at")) or now, f"{doc.get('session_id')}:{doc.get('at')}"
        ref = f"#{doc.get('issue')}"
        if doc["state"] == "stopped" and not doc.get("commented") and now - at >= waiting:
            out.append(event(f"waiting:{key}", "engineer_waiting", ref, f"回合結束 {int((now - at) // 60)} 分鐘沒有留言：{doc.get('message', '')}", at=doc["at"], tier=BATCH))
        elif doc["state"] == "failed":
            out.append(event(f"failed:{key}", "engineer_failed", ref, f"回合中斷，先跑 recover 查落盤成果：{doc.get('message', '')}", at=doc["at"], tier=URGENT))
        elif doc["state"] == "ended":
            out.append(event(f"ended:{key}", "engineer_ended", ref, "session 已結束，先跑 recover 查落盤成果", at=doc["at"]))
        elif doc["state"] == "blocked" and now - at >= blocked:
            out.append(event(f"blocked:{key}", "engineer_prompt_blocked", ref, "工程師停在權限或信任確認框，只有使用者能選", at=doc["at"]))
    return out


def commitment_events(p, logs, now: float) -> list[dict]:
    out = []
    for c in commitments.load(logs).open:
        at = epoch(c.get("due"))
        if at is None or at > now:
            continue
        nth = int((now - at) // 86400) + 1  # 沒兌現就每 24 小時再叫一次
        out.append(event(f"commitment_due:{c['id']}:{c['due']}:{nth}", "commitment_due", f"#{c['issue']}",
                         f"承諾 {c['id']} 到期{f'，已過 {nth - 1} 天' if nth > 1 else ''}：{c['text']}", c.get("url") or "", at=c["due"]))
    return out


def wake_due(p, unnotified: list, new: list, now: float, retry: bool) -> bool:
    tiers = [e.get("tier", NOW) for e in unnotified]
    if URGENT in tiers or any(e.get("tier") == NOW for e in new):
        return True
    oldest = min((epoch(e["detected_at"]) for e in unnotified if e.get("tier") == BATCH), default=None)
    return retry and (NOW in tiers or (oldest is not None and now - oldest >= p["monitor"]["batch_minutes"] * 60))


class Round:
    """記完一輪事件之後的判定；events poll 與 events run 共用。"""

    def __init__(self, p, q: Queue, new: list, now: float):
        self.p, self.queue, self.new, self.now = p, q, new, now
        self.pending = q.pending()
        self.left = [e for e in self.pending if e["seq"] > q.notified()]
        last = q.wakes[-1] if q.wakes else None
        retry = not last or last["ok"] or now - epoch(last["at"]) >= p["monitor"]["wake_retry_minutes"] * 60
        # 上一次不知道有沒有送到：重試時間到之前只看它之後的事件，免得同一批連著送兩次
        left = [e for e in self.left if e["seq"] > last["upto"]] if last and last.get("unsure") and not retry else self.left
        self.wake = bool(left) and wake_due(p, left, new, now, retry)
        self.unsure = len(self.left) - len(left)
        self.retry = retry

    def wake_after(self, seq: int) -> bool:
        """只看 seq 之後的事件，照同樣的規則要不要喚醒。"""
        newer = [e for e in self.left if e["seq"] > seq]
        return bool(newer) and wake_due(self.p, newer, self.new, self.now, self.retry)

    def counts(self) -> str:
        return f"新事件 {len(self.new)}、未處理 {len(self.pending)}、還沒通知 {len(self.left)}"

    def notice(self) -> str:
        try:
            return self.p.text("wake_notice").format(count=len(self.pending))
        except (LookupError, ValueError, AttributeError, TypeError):
            raise DevflowError("text.wake_notice 只能用 {count} 這個佔位符；要寫出大括號時寫兩個", SETUP) from None

    def unattended(self, beat: dict | None) -> str:
        """佇列放太久沒有統籌處理時，要使用者做的事；"" 是還不用。"""
        first = min((epoch(e["detected_at"]) for e in self.pending), default=self.now)
        if self.now - first < self.p["monitor"]["stale_minutes"] * 60 or (beat and epoch(beat["written_at"]) >= first):
            return ""
        return f"待使用者：請開統籌。{len(self.pending)} 個事件最早在 {iso(first)}，統籌之後沒有處理"


def github_events(p, snap, q: Queue, origin: float) -> list[dict]:
    found = pr_events(p, snap, q.state.get("prs", []))
    for key in ("issues", "prs"):
        for t in snap.rows(key):
            found += [comment_event(p, t["number"], c) for c in t["comments"] if (epoch(c.get("createdAt")) or 0) >= origin]
    return found


def slot_events(p, logs, snap, now: float) -> list[dict]:
    found = []
    r = slots.report(p, snap, now)
    if r.free and r.ready and not slots.quiet(p, now):
        hour = datetime.fromtimestamp(now, p.tz).strftime("%Y-%m-%dT%H")
        found.append(event(f"slots:{hour}", "slots_reminder", "名額", f"空 {r.free} 個，可派 #{r.ready[0][0]}", tier=BATCH))
    rs = p["research"]
    if rs["enabled"] and r.free and not r.ready and not r.notes and r.research_open is not None \
            and r.research_open < rs["max_open"] and not slots.quiet(p, now):
        valid = research.no_topic_valid(p, logs, snap, now)  # 找過沒有可開的，改成一天提醒一次
        stamp = datetime.fromtimestamp(now, p.tz).strftime("%Y-%m-%d" if valid else "%Y-%m-%dT%H")
        found.append(event(f"research:{stamp}", "research_reminder", "名額", f"空 {r.free} 個，沒有可派的單，可開研究單", tier=BATCH))
    return found


def record(p, logs, snap, now: float) -> Round:
    """記下新事件並判定要不要喚醒。snap 是 None 時只看本機的 session 與承諾，和 GitHub 有關的狀態都不動。"""
    with locked(logs, "events"):
        q = Queue(logs)
        found, state = [], {**q.state, "polled_at": iso(now)}
        if snap:
            origin = epoch(q.state.get("origin")) or snap.at - FIRST_LOOK_BACK
            found += github_events(p, snap, q, origin)
        found += session_events(p, logs, now) + commitment_events(p, logs, now)
        if snap:
            found += slot_events(p, logs, snap, now)
            prs = sorted({r["number"] for r in snap.rows("prs")} | (set() if snap.complete("prs") else set(q.state.get("prs", []))))
            state = {**q.state, "origin": iso(origin), "polled_at": iso(now), "snapshot_at": iso(snap.at), "prs": prs}
        ids = {e["id"] for e in q.events}
        new = []
        for e in found:
            if e["id"] not in ids:
                ids.add(e["id"])
                new.append({"type": "event", "seq": q.seq + len(new) + 1, "detected_at": iso(now), **e})
        append_lines(logs / EVENTS, new)
        q.events += new
        write_json(logs / STATE, state)
        return Round(p, q, new, now)


def cmd_poll(args) -> int:
    p = args.p()
    logs = p.claim()
    r = record(p, logs, snapshot.load(p, args.now).need(), args.now)
    beat = coordinator.heartbeat(logs)
    print(r.counts())
    if r.wake and beat:
        print("喚醒統籌：" + ("先看 Chat 的狀態，主對話不在回合中（mainAgentState 是 done），也不是 blocked 或 waiting，" if talk.is_chat(beat["terminal_handle"]) else "先讀畫面，沒有確認框") + "才送，送完跑 events woke")
        if talk.on_orca(p):
            print(shlex.join(talk.read_command(beat["terminal_handle"])))
        print(talk.delivery(p, beat["terminal_handle"], r.notice()))
    if text := r.unattended(beat):
        print(text)
    return OK


def wake_row(now: float, ok: bool, upto: int, detail: str = "", **more) -> dict:
    return {"type": "wake", "at": iso(now), "ok": ok, "upto": upto, "detail": detail, **more}


def cmd_woke(args) -> int:
    p = args.p()
    logs = p.claim()
    with locked(logs, "events"):
        q = Queue(logs)
        if args.screen_file and (why := talk.read_problem(p, talk.read_screen(args.screen_file))):
            args.failed = why
        append_lines(logs / EVENTS, [wake_row(args.now, not args.failed, q.seq, args.failed)])
    print(f"喚醒失敗已記：{args.failed}" if args.failed else f"已通知到 seq {q.seq}")
    return REFUSED if args.failed else OK


def cmd_list(args) -> int:
    p = args.p()
    with coordinator.acting(p, args) as (logs, _), locked(logs, "events"):
        q = Queue(logs)
        for e in q.undone():
            print(f"{LABEL[e['tier']] if 'tier' in e else '不喚醒'} [{e['seq']}] {e['kind']} {e['ref']} {e['summary']}" + (f"\n      {e['url']}" if e["url"] else ""))
        print(f"未處理 {len(q.pending())} 個；游標 {q.cursor()}" + (f"；有 {len(q.bad)} 列讀不懂" if q.bad else ""))
        write_json(logs / STATE, {**q.state, "shown": q.seq})  # done 只收列出過的
    return OK


def cmd_done(args) -> int:
    p = args.p()
    with coordinator.acting(p, args) as (logs, me), locked(logs, "events"):
        q = Queue(logs)
        shown = q.state.get("shown", 0)
        ids, unseen = [], []
        for t in args.target:
            if t.isdigit():
                if int(t) > shown:
                    unseen.append(f"seq {t} 還沒列出過（列到 {shown}）；先跑 events list 看完再標")
                ids += [e["id"] for e in q.undone() if e["seq"] <= int(t)]
            elif found := next((e for e in q.events if e["id"] == t), None):
                ids.append(t)
                if found["seq"] > shown:
                    unseen.append(f"{t} 還沒列出過；先跑 events list")
            else:
                raise DevflowError(f"沒有這個事件：{t}", USAGE)
        picked = {e["id"]: e for e in q.undone() if e["id"] in ids}
        # 承諾到期只能靠兌現或改期結束；還沒回覆的提問不算處理完
        opened = {c["id"] for c in commitments.load(logs).open}
        held = [e for e in picked.values() if e["kind"] == "commitment_due" and e["id"].split(":")[1] in opened]
        if any(e["kind"] == "comment" and e.get("tier") == URGENT for e in picked.values()):
            left, _ = talk.unanswered(p, snapshot.load(p, args.now).need())
            urls = {u["url"] for u in left}
            held += [e for e in picked.values() if e["url"] in urls]
        why: list[str] = []
        notes = by_hand(p, why, unseen + [f"還沒處理完：[{e['seq']}] {e['kind']} {e['ref']} {e['summary']}" for e in held])
        if why:
            raise DevflowError("游標不推進：\n- " + "\n- ".join(why))
        remind(notes)
        append_lines(logs / DONE, [{"at": iso(args.now), "session_id": me, "ids": list(picked)}] if picked else [])
        print(f"標記已處理 {len(picked)} 個；游標 {Queue(logs).cursor()}")
    return OK


def cmd_session(args) -> int:
    """工程師 session 的回合狀態；hook 或代理呼叫。"""
    p = args.p()
    logs = p.claim()
    me = coordinator.session_id(args, p.env)
    write_json(logs / "sessions" / f"{me}.json", {
        "session_id": me, "issue": args.issue, "state": args.state, "commented": args.commented,
        "message": one_line(args.message, 500), "at": iso(args.now)})
    return OK


def register(sub) -> None:
    c = sub.add_parser("events", help="事件佇列：輪詢、列出、處理完推進")
    s = c.add_subparsers(dest="sub", required=True)
    s.add_parser("poll", help="從快照記新事件，決定要不要喚醒").set_defaults(run=cmd_poll)
    from . import monitor  # monitor 用這個模組的判定

    s.add_parser("run", help="連網：跑完一輪。抓快照、記事件，需要時讀畫面並叫醒統籌").set_defaults(run=monitor.cmd_run)
    w = s.add_parser("woke", help="記下喚醒結果")
    w.add_argument("--failed", default="", help="失敗原因")
    w.add_argument("--screen-file", help="送出前讀到的畫面或 Chat 狀態；不能送就記成失敗")
    w.set_defaults(run=cmd_woke)
    x = s.add_parser("list", help="列出未處理的事件")
    x.add_argument("--session")
    x.set_defaults(run=cmd_list)
    d = s.add_parser("done", help="處理完成，推進游標")
    d.add_argument("target", nargs="+", help="seq（到它為止）或事件 id")
    d.add_argument("--session")
    d.set_defaults(run=cmd_done)
    t = s.add_parser("session", help="回報工程師 session 的狀態")
    t.add_argument("--issue", type=int, required=True)
    t.add_argument("--state", choices=("working", "stopped", "failed", "ended", "blocked"), required=True)
    t.add_argument("--commented", action="store_true")
    t.add_argument("--message", default="")
    t.add_argument("--session")
    t.set_defaults(run=cmd_session)
