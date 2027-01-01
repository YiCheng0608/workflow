"""單一協調者：心跳、換手、退役。統籌才能做的寫入都經過 acting()，換手後舊 session 一律被拒。

logs/ 裡的檔：coordinator-heartbeat.json（現任）、handoff-<session>.json（換手標記）、
retired-coordinators.jsonl（已換手的 session，只增不改）、busy-<session>.json（進行中的關鍵動作）、
compactions/<session>.jsonl（hook 記的壓縮，子代理的那幾列有 agent_id）。"""

from __future__ import annotations

import json
import os
import re
import shlex
from contextlib import contextmanager

from . import paths
from .util import (HANDOFF, OK, REFUSED, SETUP, USAGE, DevflowError, append_lines, by_hand, epoch, iso, locked,
                   read_json, read_lines, remind, write_json)

HEARTBEAT = "coordinator-heartbeat.json"
RETIRED = "retired-coordinators.jsonl"
SESSION_VARS = ("DEVFLOW_SESSION", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID")
ROLE = "DEVFLOW_ROLE"  # reviewer：獨立審查的 session


def session_id(args, env) -> str:
    raw = getattr(args, "session", None) or next((env[v] for v in SESSION_VARS if env.get(v)), "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", raw or ""):
        raise DevflowError(f"需要 session id：--session 或環境變數 {'、'.join(SESSION_VARS)}", USAGE)
    return raw


def cmd_whoami(args) -> int:
    """開工留言要寫的 session、branch、HEAD。"""
    from . import slots

    p = args.p()
    print(f"session {session_id(args, p.env)}")
    print(f"branch {slots.git(p, 'branch', '--show-current') or '（detached）'}")
    print(f"HEAD {slots.git(p, 'rev-parse', 'HEAD')}")
    return OK


def heartbeat(logs) -> dict | None:
    path = logs / HEARTBEAT
    if not path.is_file():
        return None
    doc = read_json(path, "心跳檔")
    if not isinstance(doc, dict) or not doc.get("session_id") or epoch(doc.get("written_at")) is None:
        raise DevflowError(f"心跳檔讀不懂，先看內容再處理：{path}", SETUP)
    return doc


def retired(logs) -> dict[str, dict]:
    rows, bad = read_lines(logs / RETIRED)
    if bad:
        raise DevflowError(f"{logs / RETIRED} 第 {bad[0]} 列讀不懂，不能確認誰已退役", SETUP)
    return {r["session_id"]: r for r in rows if isinstance(r.get("session_id"), str)}


def marker(logs, session: str):
    return logs / f"handoff-{session}.json"


def refuse_reason(logs, session: str) -> str:
    """這個 session 為什麼不能以統籌身分寫入；"" 是可以。"""
    if row := retired(logs).get(session):
        return f"這個 session 已換手給 {row.get('successor_session_id') or '新統籌'}，不能再寫入；請關掉這個分頁"
    beat = heartbeat(logs)
    if beat is None:
        return "還沒有統籌；先跑 coordinator start"
    if beat["session_id"] != session:
        return f"現任統籌是 {beat['session_id']}（心跳 {beat['written_at']}），這個 session 不能寫入"
    if marker(logs, session).exists():
        return "已寫換手標記，不再合併、派工、留言；換手失敗時跑 coordinator abort"
    return ""


@contextmanager
def acting(p, args):
    """以統籌身分寫入：握著鎖核對身分，寫完才放，換手不會插在中間。"""
    logs = p.claim()
    session = session_id(args, p.env)
    with locked(logs, "coordinator"):
        if reason := refuse_reason(logs, session):
            raise DevflowError(reason, REFUSED)
        yield logs, session


def alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":  # Windows 的 os.kill 會結束程序，不拿來探測
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@contextmanager
def critical(p, args, what: str):
    """派工、結案、發布記錄這類要做一陣子的動作：做完之前不能換手。"""
    with acting(p, args) as (logs, session):
        path = logs / f"busy-{session}.json"
        if path.is_file() and alive(read_json(path, "進行中標記").get("pid")):
            raise DevflowError(f"這個 session 還有動作在跑：{path}")
        write_json(path, {"pid": os.getpid(), "what": what, "at": iso(args.now)})
    try:
        yield logs, session
    finally:
        path.unlink(missing_ok=True)


def busy(logs, session: str) -> str:
    path = logs / f"busy-{session}.json"
    if not path.is_file():
        return ""
    doc = read_json(path, "進行中標記")
    return f"{doc.get('what')}（pid {doc.get('pid')}，{doc.get('at')} 起）" if alive(doc.get("pid")) else ""


def beat(logs, session: str, terminal: str, now: float) -> None:
    write_json(logs / HEARTBEAT, {"session_id": session, "terminal_handle": terminal, "written_at": iso(now)})


def fresh(p, doc: dict, now: float) -> bool:
    return now - epoch(doc["written_at"]) < p["coordinator"]["heartbeat_minutes"] * 60


def retire(logs, old: dict, session: str, terminal: str, now: float) -> None:
    append_lines(logs / RETIRED, [{"session_id": old["session_id"], "terminal_handle": old.get("terminal_handle", ""),
                                   "successor_session_id": session, "successor_terminal_handle": terminal,
                                   "retired_at": iso(now)}])


# --- 換手條件：壓縮次數與 context

def compaction_log(logs, session: str):
    return logs / "compactions" / f"{session}.jsonl"


def hook_compactions(logs, session: str) -> int | None:
    """hook 記的主對話壓縮次數；沒有紀錄是 None，分不出是沒壓縮過還是沒裝 hook。
    子代理壓縮時 session_id 與紀錄路徑都是父 session 的，只能用 agent_id 分。
    摘要雜湊相同的是同一次。沒有摘要的列分不出是不是同一次：有別的列認得出來就不算它們，全都沒有才合起來算 1 次。"""
    path = compaction_log(logs, session)
    if not path.is_file():
        return None
    rows, bad = read_lines(path)
    if bad or any(not isinstance(r.get("agent_id"), str) or not isinstance(r.get("summary", ""), str) for r in rows):
        raise DevflowError(f"hook 的壓縮紀錄有讀不懂的列：{path}")
    seen = {r.get("summary", "") for r in rows if not r["agent_id"]}
    return len(seen - {""}) or len(seen)


def transcript(env, session: str):
    """代理自己存的對話紀錄；同一個 id 有好幾份時用最後改過的。"""
    claude = {paths.install_targets(None, env)["claude-user"].parent, paths.home(env) / ".claude"}
    found = [f for root in claude for f in (root / "projects").glob(f"*/{session}.jsonl")]
    found += (paths.codex_home(env) / "sessions").glob(f"*/*/*/rollout-*-{session}.jsonl")
    if not found:
        raise DevflowError("找不到這個 session 的對話紀錄")
    return max(found, key=lambda f: f.stat().st_mtime)


def _tokens(row: dict) -> int | None:
    """這一列是主對話的一次模型呼叫時，它送進去的 token 數；不是就 None。"""
    if row.get("type") == "event_msg":  # Codex；input_tokens 已含快取，壓縮後會先寫一列 0
        usage = row["payload"]["info"]["last_token_usage"] if row["payload"].get("type") == "token_count" and row["payload"].get("info") else {}
        return usage.get("input_tokens") or None
    if row.get("type") != "assistant" or row.get("isSidechain") or row["message"].get("model") == "<synthetic>":
        return None
    usage = row["message"]["usage"]
    return usage["input_tokens"] + usage.get("cache_read_input_tokens", 0) + usage.get("cache_creation_input_tokens", 0)


def read_transcript(path) -> tuple[int, int | None]:
    """(主對話壓縮次數, 最後一次呼叫的 context；壓縮後還沒有呼叫是 None)。
    一次模型呼叫都認不出來就當成格式不認得：這時沒看到壓縮不代表 0 次。"""
    count, context, known, seen = 0, None, False, set()
    with open(path, "rb") as f:
        for raw in f:
            marks = b"compact_boundary" in raw or b'"compacted"' in raw
            if not marks and b'"assistant"' not in raw and b'"token_count"' not in raw:
                continue
            try:
                row = json.loads(raw)
            except (ValueError, RecursionError):
                if marks and raw.endswith(b"\n"):  # 沒有換行的是正在寫的最後一列
                    raise DevflowError("對話紀錄裡有壓縮的那一列讀不懂") from None
                continue
            if not isinstance(row, dict):
                continue
            if row.get("type") == "compacted" or row.get("subtype") == "compact_boundary" and row.get("type") == "system" and not row.get("isSidechain"):
                mark = row.get("uuid")
                if isinstance(mark, str):
                    if mark in seen:  # 同一列又寫了一次
                        continue
                    seen.add(mark)
                count, context = count + 1, None
                continue
            try:
                tokens = _tokens(row)
            except (KeyError, TypeError, AttributeError):
                continue
            if type(tokens) is int:
                context, known = tokens, True
    if not known and not count:
        raise DevflowError("對話紀錄的格式不認得，沒有一列看得出 token 數")
    return count, context


def measured(p, logs, session: str, compactions: int | None, context: int | None) -> tuple[int | None, int | None, list[str]]:
    """(壓縮次數, context, 要印的說明)。手動給的優先；讀不到是 None 並說明原因，不當成 0，也不中斷。
    對話紀錄與 hook 都只算主對話、同一次只算一次，剩下的誤差只會是少算（紀錄換了寫法、hook 中途才裝、摘要認不出來），所以次數取大的。"""
    if compactions is not None and context is not None:
        return compactions, context, []

    def attempt(read):
        try:
            return read(), ""
        except DevflowError as e:
            return None, str(e)
        except OSError as e:
            return None, f"讀檔失敗（{e.strerror or type(e).__name__}）"

    found, lost = attempt(lambda: read_transcript(transcript(p.env, session)))
    notes = []
    if compactions is None:
        hooked, broken = attempt(lambda: hook_compactions(logs, session))
        why = "；".join(x for x in (lost, broken) if x)
        compactions = max((n for n in (found and found[0], hooked) if n is not None), default=None)
        if compactions is None:
            notes.append(f"壓縮次數讀不到：{why}{'' if broken else '；hook 也沒有這個 session 的紀錄'}。用 --compactions 給")
        else:
            notes.append(f"壓縮 {compactions} 次" + (f"（另一個來源讀不到：{why}）" if why else ""))
    if context is None:
        context = found[1] if found else None
        notes.append(f"context {context}" if context is not None else f"context 讀不到：{lost or '最後一次壓縮之後沒有看得懂的呼叫'}。用 --context 給")
    return compactions, context, notes


def handoff_reasons(p, compactions: int | None, context: int | None) -> list[str]:
    limit = p["coordinator"]
    out = []
    if compactions is not None and compactions >= limit["max_compactions"]:
        out.append(f"壓縮 {compactions} 次（上限 {limit['max_compactions']}）")
    if context is not None and context > limit["max_context_tokens"]:
        out.append(f"context {context}（門檻 {limit['max_context_tokens']}）")
    return out


def cmd_start(args) -> int:
    p = args.p()
    logs, me = p.claim(), session_id(args, p.env)
    with locked(logs, "coordinator"):
        if me in retired(logs):
            raise DevflowError("這個 session 已退役，不能再當統籌")
        old = heartbeat(logs)
        if old and old["session_id"] != me:
            if fresh(p, old, args.now):
                raise DevflowError(
                    f"已有統籌 {old['session_id']}（terminal {old.get('terminal_handle')}，心跳 {old['written_at']}）；"
                    "請它處理佇列，或由它 coordinator handoff 後再 take-over")
            if what := busy(logs, old["session_id"]):
                raise DevflowError(f"前任還有動作在跑：{what}")
            retire(logs, old, me, args.terminal, args.now)
        beat(logs, me, args.terminal, args.now)
    print(f"統籌是 {me}（terminal {args.terminal}）")
    if old and old["session_id"] != me:
        print(f"前任 {old['session_id']} 心跳過期，已退役")
    return OK


def cmd_beat(args) -> int:
    p = args.p()
    with acting(p, args) as (logs, me):
        old = heartbeat(logs)
        beat(logs, me, args.terminal or old.get("terminal_handle", ""), args.now)
    compactions, context, notes = measured(p, logs, me, args.compactions, args.context)
    for text in notes:
        print(text)
    reasons = handoff_reasons(p, compactions, context)
    print("已達換手條件：" + "、".join(reasons) if reasons else "心跳已更新")
    return HANDOFF if reasons else OK


def cmd_handoff(args) -> int:
    from . import commitments, snapshot

    p = args.p()
    with acting(p, args) as (logs, me):
        if what := busy(logs, me):
            raise DevflowError(f"還有動作在跑，做完再換手：{what}")
        book = commitments.load(logs)
        missing, notes = commitments.unrecorded(p, snapshot.load(p, args.now).need(), book)
        why: list[str] = []
        soft = by_hand(p, why, [f"承諾沒登記：{u}" for u in missing] + notes)
        if why:
            raise DevflowError("換手前承諾都要在承諾檔：\n- " + "\n- ".join(why))
        old = heartbeat(logs)
        write_json(marker(logs, me), {"session_id": me, "terminal_handle": old.get("terminal_handle", ""), "at": iso(args.now)})
    agent = p["agents"][p["dispatch"]["provider"]]
    role = agent["coordinator"]
    launch = fill(agent["coordinator_launch"], role)
    remind(soft)
    print("已寫換手標記；這個 session 從現在起不能以統籌身分寫入。接著：")
    if p["dispatch"]["backend"] == "orca":
        print(shlex.join(["orca", "terminal", "create", "--worktree", f"path:{p.root}", "--title", "統籌",
                          "--command", shlex.join(launch), "--json"]))
    else:
        print(f"在 {p.root} 開新的 terminal 啟動：{shlex.join(launch)}")
    print(f"新 session 先讀 dev-workflow 的 references/coordinator.md，再跑：devflow.py coordinator take-over {me} --terminal <自己的 handle>")
    print(f"{p['coordinator']['successor_minutes']} 分鐘內沒接上就跑 coordinator abort 照常處理")
    return OK


def fill(argv: list[str], values: dict) -> list[str]:
    """填入 {鍵}；值是空的就連同前面那個旗標一起省略（例如不指定 model）。"""
    out: list[str] = []
    for word in argv:
        text = word
        for key, value in values.items():
            text = text.replace("{" + key + "}", str(value))
        if not text and word:
            if out and out[-1].startswith("-"):
                out.pop()
            continue
        out.append(text)
    return out


def cmd_take_over(args) -> int:
    from . import commitments, events, talk

    p = args.p()
    logs, me = p.claim(), session_id(args, p.env)
    with locked(logs, "coordinator"):
        old = heartbeat(logs)
        if me in retired(logs):
            raise DevflowError("這個 session 已退役，不能接手")
        if old is None or old["session_id"] != args.old:
            raise DevflowError(f"心跳記的統籌是 {old['session_id'] if old else '（沒有）'}，不是 {args.old}")
        if args.old == me:
            raise DevflowError("不能接手自己")
        if not marker(logs, args.old).exists() and fresh(p, old, args.now):
            raise DevflowError("前任沒有寫換手標記，心跳也還新；由它先跑 coordinator handoff")
        if what := busy(logs, args.old):
            raise DevflowError(f"前任還有動作在跑，等它做完：{what}")
        book = commitments.load(logs)  # 讀不懂就停在這裡，不接手一份看不全的承諾
        retire(logs, old, me, args.terminal, args.now)
        beat(logs, me, args.terminal, args.now)
        marker(logs, args.old).unlink(missing_ok=True)
    print(f"已接手：{args.old} 退役，之後它的統籌寫入都會被拒")
    print("先讀現況頁：devflow.py patrol --overview（快照過期時先跑 snapshot fetch，再跑 events poll）。它只是索引，對某張單動作前再讀那張單的原文")
    print(f"未兌現的承諾 {len(book.open)} 則：")
    for line in commitments.listing(p, book, args.now):
        print("  " + line)
    pending = events.Queue(logs).pending()
    print(f"未處理的事件 {len(pending)} 個" + (f"（seq {pending[0]['seq']}～{pending[-1]['seq']}）" if pending else ""))
    handle = old.get("terminal_handle") or ""
    if talk.is_chat(handle):
        print(f"舊 Chat {handle}：先讀對話，有使用者送出的交代就補到治理單；輸入框裡沒送出的字從這裡讀不到。都處理完再請使用者在 Orca 關掉這個 Chat 分頁")
        if talk.on_orca(p):
            print(shlex.join(["orca", "agent", "read", "--id", handle, "--limit", "20", "--json"]))
    elif handle:
        print(f"舊 terminal {handle}：先讀畫面，有使用者送出的交代就補到治理單。輸入框裡沒送出的文字可能是介面的建議字，"
              "先向使用者確認是不是本人要說的，確認了才補。都處理完再關")
        if p["dispatch"]["backend"] == "orca":
            print(shlex.join(["orca", "terminal", "read", "--terminal", handle, "--screen", "--json"]))
    return OK


def cmd_abort(args) -> int:
    p = args.p()
    logs, me = p.claim(), session_id(args, p.env)
    with locked(logs, "coordinator"):
        old = heartbeat(logs)
        if me in retired(logs) or not old or old["session_id"] != me:
            raise DevflowError("新統籌已接手，不能取消換手")
        if not marker(logs, me).exists():
            raise DevflowError("沒有換手標記")
        marker(logs, me).unlink()
        beat(logs, me, old.get("terminal_handle", ""), args.now)
    print("換手已取消；在治理單記「換手失敗：<新 handle>」，下次處理佇列時再試")
    return OK


def cmd_status(args) -> int:
    p = args.p()
    logs = p.logs
    now = heartbeat(logs)
    if not now:
        print("沒有統籌")
        return REFUSED
    state = "換手中" if marker(logs, now["session_id"]).exists() else ("在線" if fresh(p, now, args.now) else "心跳過期")
    print(f"{state}：{now['session_id']}（terminal {now.get('terminal_handle')}，心跳 {now['written_at']}）；已退役 {len(retired(logs))} 個")
    return OK if state == "在線" else REFUSED


def register(sub) -> None:
    c = sub.add_parser("whoami", help="印出這個 session 的 id、branch 與 HEAD")
    c.add_argument("--session", help="預設讀環境變數")
    c.set_defaults(run=cmd_whoami)
    c = sub.add_parser("coordinator", help="單一協調者：心跳、換手、接手")
    s = c.add_subparsers(dest="sub", required=True)

    def add(name, run, text, terminal=None):
        x = s.add_parser(name, help=text)
        x.add_argument("--session", help="預設讀環境變數")
        if terminal is not None:
            x.add_argument("--terminal", required=terminal, default="", help="自己的 terminal handle；在 Orca Chat 裡是 orca_session_id:$ORCA_AGENT_SESSION_ID")
        x.set_defaults(run=run)
        return x

    add("start", cmd_start, "沒有統籌時開始", True)
    b = add("beat", cmd_beat, "更新心跳並判斷換手條件", False)
    b.add_argument("--compactions", type=int, help="主對話壓縮了幾次；預設自己讀")
    b.add_argument("--context", type=int, help="目前 context 的 token 數；預設自己讀")
    add("handoff", cmd_handoff, "寫換手標記，停止自己的寫入")
    t = add("take-over", cmd_take_over, "接手，前任退役", True)
    t.add_argument("old", help="前任的 session id")
    add("abort", cmd_abort, "換手失敗，恢復自己")
    s.add_parser("status", help="現任是誰").set_defaults(run=cmd_status)
