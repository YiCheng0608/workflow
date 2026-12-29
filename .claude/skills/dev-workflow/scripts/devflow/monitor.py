"""events run：跑完一輪。抓快照、記事件，該叫醒統籌時讀 terminal 畫面或 Chat 狀態、送一行固定短訊、記結果。

只跑一輪就結束，不常駐；要定時跑由使用者自己設排程（references/platforms.md）。
同時只有一輪：logs/.round.lock 由作業系統鎖住，程序不管怎麼結束都會放開。
動手前先寫一列「結果不明」的喚醒，送完再寫結果。中途被打斷，或結果寫不進去時，那一列就是最後一筆：
下一輪不會馬上重送同一批，過了 monitor.wake_retry_minutes 還沒處理才再送一次。"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager

from . import coordinator, events, snapshot, talk
from .snapshot import SIGNALS, STOPS
from .util import OK, PARTIAL, SETUP, DevflowError, append_lines, epoch, iso, locked

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

LOCK = ".round.lock"
READ_SECONDS = 15
SEND_SECONDS = 45  # send_command 自己最多等 30 秒看有沒有開始回合
TURN_SECONDS, TURN_LIMIT = 10, 20  # Chat 收下之後等回合開始的秒數，與那個命令的時限；含在 SEND_SECONDS 裡
RESERVE = READ_SECONDS + SEND_SECONDS + 15  # 抓快照之後要留給喚醒與記錄的時間
LOOKUP_SECONDS, LOOKUP_LIMIT = 5, 10  # 再送之前查上一次的秒數，與那個命令的時限
SENT, NOT_SENT, UNSURE = "sent", "not_sent", "unsure"
WAITING, UNREAD = "waiting", "unread"  # 只有 turn 用：回合還沒開始、現在讀不到
BLOCKED = "停在權限或信任確認框，只有使用者能選"
REFUSED = {"permission": BLOCKED, "approval-unseen": "有還沒看過的核可要求", "no-agent": "terminal 裡沒有代理"}  # Orca 的 refusedReason
UNOBSERVED = {"permission": "收下之後停在權限確認框", "incarnation_replaced": "terminal 裡的程序換過了"}  # prompt.observation


@contextmanager
def only_one(logs):
    """拿到鎖時給 None；另一輪還在跑時給它的說明。"""
    with open(logs / LOCK, "a+", encoding="utf-8") as f:
        try:
            if fcntl:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                f.seek(1000)  # 鎖在內容之後，另一輪才讀得到是誰
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except (BlockingIOError, PermissionError):
            f.seek(0)
            yield f.read(200).strip() or "剛開始"
            return
        except OSError as e:
            raise DevflowError(f"鎖不了 {logs / LOCK}（{e.strerror or type(e).__name__}）；資料目錄要放在支援檔案鎖的本機磁碟", SETUP) from None
        f.seek(0)
        f.truncate()
        f.write(f"pid {os.getpid()}，{iso(time.time())} 開始")
        f.flush()
        yield None


def call(p, argv: list[str], seconds: float) -> tuple[dict | None, str]:
    """跑一個 orca 命令，回傳（它印的 JSON, 讀不到的原因）。不經 shell；超過時限就連它開的子程序一起收掉。"""
    procs: list[subprocess.Popen] = []
    with tempfile.TemporaryFile() as out:
        try:
            try:
                with SIGNALS:
                    procs.append(subprocess.Popen([p.tool("orca"), *argv[1:]], cwd=p.root, env=p.env, stdin=subprocess.DEVNULL, stdout=out,
                                                  stderr=subprocess.DEVNULL, start_new_session=True))
                code = procs[0].wait(seconds)
            finally:
                snapshot.stop(procs)
        except subprocess.TimeoutExpired:
            return None, f"orca 超過 {seconds:g} 秒沒有回應"
        except OSError as e:
            return None, f"執行不了 orca（{e.strerror}）"
        finally:
            snapshot.stop(procs)
        out.seek(0)
        try:
            doc = json.loads(out.read().decode("utf-8", "replace"))
        except ValueError:
            doc = None
    return (doc, "") if isinstance(doc, dict) else (None, f"orca 沒有印出 JSON（exit {code}）")


def _part(doc: dict, key: str) -> dict:
    return doc[key] if isinstance(doc.get(key), dict) else {}


def _error(doc: dict) -> tuple[str, bool]:
    """（錯誤代碼, Orca 有沒有明說沒送出任何輸入）；不印 Orca 的其他內容。"""
    error = _part(doc, "error")
    data = _part(error, "data")
    code = str(error.get("code") or "沒有代碼")
    nothing = data.get("effectsApplied") is False or data.get("requestSent") is False or code == "agent_prompt_blocked" \
        or "no input was sent" in str(error.get("message") or "").lower()
    # 同一個代碼也用在「收下了但沒有回條」，那時 deliveryOutcome 是 unknown
    return code if re.fullmatch(r"[\w.-]{1,60}", code) else "代碼不認得", nothing and data.get("deliveryOutcome") != "unknown"


def look(p, terminal: str) -> str:
    """現在不能送字的原因；"" 是可以。"""
    if terminal.startswith(("structworker_", "structured-agent-session-")):  # Orca 給 Chat 的 handle，沒有畫面
        return "這是 Orca Chat 的 handle，terminal 的命令用不了；改用 orca_session_id:<id> 登記"
    try:
        talk.send_command(terminal, "")  # 只核對 handle 的寫法
        doc, why = call(p, talk.read_command(terminal), READ_SECONDS)
    except DevflowError as e:  # handle 不對，或找不到 orca
        return str(e)
    if why:
        return f"讀不到畫面：{why}"
    if doc.get("ok") is False:
        return f"讀不到畫面：terminal 不在或讀不了（{_error(doc)[0]}）"
    try:
        if doc["result"]["terminal"]["status"] == "exited":
            return "terminal 已經結束"
    except (KeyError, TypeError):
        pass
    try:
        return talk.screen_problem(p, doc)
    except (AttributeError, TypeError, ValueError):
        return "讀不到畫面：orca 的輸出格式不認得"


def send(p, terminal: str, text: str) -> tuple[str, str]:
    """（結果, 說明）。明確收下才算送出，明說沒有送進去才算沒送；其他都可能已經送到。"""
    doc, why = call(p, talk.send_command(terminal, text), SEND_SECONDS)
    if why:
        return UNSURE, why
    if doc.get("ok") is not True:
        code, nothing = _error(doc)
        if nothing:
            return NOT_SENT, BLOCKED if code == "agent_prompt_blocked" else f"Orca 沒有送出（{code}）"
        return UNSURE, f"Orca 回報失敗（{code}）"
    got = _part(_part(doc, "result"), "send")
    settled = _part(got, "writeSettlement").get("outcome", "沒有寫") if got.get("writeSettlement") is not None else None
    if got.get("accepted") is True and settled in (None, "accepted"):
        why = UNOBSERVED.get(str(_part(got, "prompt").get("observation")))
        return (UNSURE, f"Orca 沒有觀察到送達（{why}）") if why else (SENT, "")
    if got.get("accepted") is False and got.get("bytesWritten") == 0 and settled in (None, "refused"):
        return NOT_SENT, f"Orca 拒收：{REFUSED.get(str(got.get('refusedReason')), '沒有說明原因')}"
    return UNSURE, "Orca 沒有說清楚有沒有寫進去"


def look_chat(p, chat: str) -> tuple[str, bool]:
    """（現在不能送的原因, 是不是正在回合中）。"""
    try:
        doc, why = call(p, talk.read_command(chat), READ_SECONDS)
    except DevflowError as e:
        return str(e), False
    if why:
        return f"讀不到 Chat 的狀態：{why}", False
    if doc.get("ok") is not True:
        code = _error(doc)[0]
        return "讀不到 Chat 的狀態：" + {"agent_unknown": "這台 Orca 沒有這個 Chat", "invalid_argument": "這個版本的 Orca 沒有 agent show 命令"}.get(code, f"Orca 回報 {code}"), False
    return talk.chat_state(doc, chat)


def send_chat(p, chat: str, text: str) -> tuple[str, str, str]:
    """（結果, 說明, Orca 的 requestId）；SENT 是 Chat 收下了，有沒有開始回合由 turn 查。"""
    doc, why = call(p, talk.send_command(chat, text), SEND_SECONDS - TURN_LIMIT)
    if why:
        return UNSURE, why, ""
    if doc.get("ok") is not True:
        error = _part(doc, "error")
        data, said = _part(error, "data"), str(error.get("message") or "").lower()
        code, nothing = _error(doc)
        nothing = nothing or "nothing was sent" in said or said.startswith("unknown command:")
        if nothing and code != "operation_unknown":  # 這個代碼是「可能已經收下」
            return NOT_SENT, f"Orca 沒有送出（{code}）", ""
        return UNSURE, f"Orca 回報失敗（{code}）", _request(data.get("orchestrationRequestId") or data.get("requestId"))
    got = _part(doc, "result")
    receipt = _part(got, "receipt")
    request = _request(receipt.get("requestId"))
    if got.get("status") != "accepted" or f"orca_session_id:{receipt.get('orcaSessionId')}".lower() != chat.lower():
        return UNSURE, "Orca 沒有說清楚 Chat 有沒有收下", request
    if not request:
        return SENT, "Chat 已收下，沒有給可以查回合的 requestId", ""
    return SENT, "", request


def _request(value) -> str:
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][\w.-]{0,127}", value) else ""


def turn(p, request: str, seconds: int, limit: float) -> tuple[str, str]:
    """（收下訊息的那個回合到哪了, 說明）；"" 是這個版本的 Orca 查不了。只查，不會再送一次。"""
    doc, why = call(p, ["orca", "agent", "wait", "--request-id", request, "--timeout", str(seconds), "--json"], limit)
    if why:
        return UNREAD, f"現在查不到 Chat 的回合：{why}"
    if doc.get("ok") is not True:
        code = _error(doc)[0]
        return ("", "Chat 已收下，這個版本的 Orca 查不了回合") if code in ("invalid_argument", "incompatible_runtime") else (UNREAD, f"現在查不到 Chat 的回合（{code}）")
    got = _part(doc, "result")
    status, stage = got.get("status"), got.get("stage")
    if status == "done":
        return SENT, "回合已結束" if got.get("outcome") == "success" else "Chat 已收下，但那個回合沒有成功結束"
    if status == "timed_out":
        return (SENT, "回合已開始") if stage == "turn_running" else (WAITING, "短訊排在 Chat 目前的回合之後" if stage == "queued" else "Chat 收到短訊，回合還沒開始")
    if status == "refused":
        return NOT_SENT, "Chat 在開始回合之前退回"
    if status == "unproven" and got.get("reason") == "unread":
        return UNREAD, "Orca 現在讀不到 Chat 的回合"
    return UNSURE, "Orca 找不到處理短訊的回合"


def open_request(q: events.Queue, chat: str) -> dict | None:
    """送給這個 Chat、還沒有結論的最近一次；後來沒送成的紀錄不會蓋掉它。"""
    closed = set()
    for w in reversed(q.wakes):
        if w["ok"]:
            return None
        if w.get("request") and w.get("to") == chat:
            if w.get("unsure") and w["request"] not in closed:
                return w
            closed.add(w["request"])
    return None


def settle(p, logs, r: events.Round, chat: str, before: dict, now: float) -> tuple[events.Round, str]:
    """先查上一次：收下了就補記；（新的判定, 同一批還不能再送的原因）。退回或沒有結論時照常再送。"""
    found, why = turn(p, before["request"], LOOKUP_SECONDS, LOOKUP_LIMIT)
    if found in (WAITING, UNREAD):
        return r, why
    if found != SENT:
        return r, ""
    with SIGNALS, locked(logs, "events"):
        append_lines(logs / events.EVENTS, [events.wake_row(now, True, before["upto"], "查到上一次已收下", request=before["request"], to=chat)])
        print(f"上一次結果不明的短訊其實已收下，補記到 seq {before['upto']}")
        return events.Round(p, events.Queue(logs), r.new, now), ""


def moved(logs, terminal: str) -> str:
    """讀畫面的時候統籌換手或換了 terminal；"" 是沒有。"""
    try:
        beat = coordinator.heartbeat(logs)
    except DevflowError as e:
        return str(e)
    if not beat or beat.get("terminal_handle") != terminal:
        return "統籌剛換了 " + ("Chat 或 terminal" if talk.is_chat(terminal) else "terminal")
    return "統籌剛開始換手" if coordinator.marker(logs, beat["session_id"]).exists() else ""


def begin(p, logs, r: events.Round, now: float) -> tuple[str, int]:
    """寫下「結果不明」的喚醒，回傳（要送的短訊, 涵蓋到哪個 seq）。這時才發現都處理完了就不送。"""
    with SIGNALS, locked(logs, "events"):
        again = events.Round(p, events.Queue(logs), r.new, now)
        if not again.wake:
            return "", 0
        text = again.notice()  # 組不出來就在寫下紀錄之前停
        append_lines(logs / events.EVENTS, [events.wake_row(now, False, again.queue.seq, "開始喚醒，還沒有結果", unsure=True)])
        return text, again.queue.seq


def failing(logs) -> str:
    """現在還沒通知的那批連續幾次沒送成、從什麼時候起；只有一次時是 ""。
    一次喚醒的「結果不明」與結果是同一個 at，只算一次。"""
    with locked(logs, "events"):
        q = events.Queue(logs)
    first = min((e["seq"] for e in q.pending() if e["seq"] > q.notified()), default=None)
    if first is None:
        return ""
    tail = []
    for row in reversed(q.wakes):
        if row["ok"] or row["upto"] < first:  # 更早的是已經處理完的事件
            break
        tail.append(row["at"])
    count = len(set(tail))
    return f"從 {tail[-1]} 起連續 {count} 次沒有送成或結果不明" if count > 1 else ""


def ask_user(logs, chat: bool) -> None:
    if text := failing(logs):
        print(f"待使用者：{text}，請到統籌的 {'Chat' if chat else 'terminal'} 看一下")


def wake(p, logs, r: events.Round, clock, end: float) -> int:
    beat = coordinator.heartbeat(logs)
    if not beat:
        print(f"要叫醒統籌，但沒有統籌心跳，不送：{r.notice()}")
        return PARTIAL
    terminal = beat.get("terminal_handle") or ""
    if coordinator.marker(logs, beat["session_id"]).exists():
        print(f"統籌正在換手，這一輪不送：{r.notice()}")
        return PARTIAL
    if not talk.on_orca(p):
        print(f"沒有 Orca，不會自動送，也沒有記成已喚醒。{talk.delivery(p, terminal, r.notice())}")
        print("貼上之後跑 events woke")
        return OK
    chat = talk.is_chat(terminal)
    before = open_request(r.queue, terminal) if chat else None
    if end - time.monotonic() < READ_SECONDS + SEND_SECONDS + (LOOKUP_LIMIT if before else 0):
        print("這一輪剩下的時間不夠讀畫面與送字，留給下一輪")
        return PARTIAL
    why = hold = ""
    if before:
        r, hold = settle(p, logs, r, terminal, before, clock())
        if not r.wake:
            print("沒有別的要通知，不用再送")
            return OK
    if chat:
        # 正在回合中就不送：排進去的短訊收不回來，那個回合裡統籌可能處理完事件，也可能換手
        why, working = look_chat(p, terminal)
        if working and not why:
            print(f"統籌的 Chat 正在回合中，這一輪不送，下一輪再看：{r.notice()}")
            return PARTIAL
        if hold and not why and not r.wake_after(before["upto"]):  # 只擋同一批；之後的新事件照常叫
            print(f"上一次的短訊還沒有結論（{hold}），同一批不重送，下一輪再查")
            if clock() - epoch(before["at"]) >= p["monitor"]["wake_retry_minutes"] * 60:
                print(f"待使用者：{before['at']} 送出的短訊一直沒有結論，請到統籌的 Chat 看一下")
            return PARTIAL
    now = clock()
    text, upto = begin(p, logs, r, now)
    if not text:
        print("事件剛剛處理完了，不用喚醒")
        return OK
    # 讀到可以送的畫面或狀態之後馬上送，中間只看本機的心跳與換手標記
    why, request = why or ("" if chat else look(p, terminal)) or moved(logs, terminal), ""
    if why:
        result = NOT_SENT
    elif chat:
        result, why, request = send_chat(p, terminal, text)
    else:
        result, why = send(p, terminal, text)
    more = {"request": request, "to": terminal} if request else {}

    def note(detail: str) -> bool:
        """寫下帶 requestId 的「結果不明」；寫不進去是 False。"""
        try:
            with SIGNALS, locked(logs, "events"):
                append_lines(logs / events.EVENTS, [events.wake_row(now, False, upto, detail, unsure=True, **more)])
            return True
        except (OSError, DevflowError) as e:
            print(f"requestId {request} 沒有記下來（{e}）")
            return False

    noted = False
    if more and result != NOT_SENT:  # 等回合之前先寫：這時被中斷，下次仍查得到
        noted = note(why or "Chat 已收下，還沒查到回合")
        if result == SENT:
            result, why = turn(p, request, TURN_SECONDS, TURN_LIMIT)
            result = {"": SENT, WAITING: UNSURE, UNREAD: UNSURE}.get(result, result)
    retry = p["monitor"]["wake_retry_minutes"]
    if more and result == UNSURE and not noted:
        noted = note(why)
    later = f"{retry} 分鐘內不重送同一批，之後還沒處理" + ("就先查這一次，沒收下才再送" if noted else "會再送一次")
    if result == UNSURE:
        print(f"不確定有沒有送到：{why}。{later}")
        ask_user(logs, chat)
        return PARTIAL
    said = f"已送出：{text}" + (f"（{why}）" if why else "") if result == SENT else f"沒有送字：{why}。要通知的內容：{text}"
    try:
        with SIGNALS, locked(logs, "events"):
            append_lines(logs / events.EVENTS, [events.wake_row(now, result == SENT, upto, why, **more)])
    except (OSError, DevflowError) as e:
        print(f"{said}\n這個結果沒有記下來（{e}）。{later}")
        return PARTIAL
    print(f"{said}\n" + (f"已通知到 seq {upto}" if result == SENT else "喚醒失敗已記"))
    if result == SENT:
        return OK
    ask_user(logs, chat)
    return PARTIAL


def one_round(p, logs, now: float, end: float) -> int:
    began, code = time.monotonic(), OK

    def clock() -> float:
        return now + time.monotonic() - began

    print(f"[{iso(now)}] 開始一輪")
    snap = None
    try:
        snapshot.refresh(p, logs, now, min(snapshot.FETCH_SECONDS, end - time.monotonic() - RESERVE))
        snap = snapshot.load(p, clock()).need()
    except DevflowError as e:
        print(f"GitHub 讀不到：{e}\n這一輪只看本機的承諾與 session，不用舊快照判定")
        code = PARTIAL
    try:
        r = events.record(p, logs, snap, clock())
    except DevflowError as e:
        raise DevflowError(f"{e}\n事件沒有記下來，也沒有喚醒；下一輪會重看。鎖被占用而沒有別的命令在跑時，是上一個被強制結束，一分鐘後自動收回", e.code) from None
    print(r.counts())
    if r.unsure:
        print(f"上一次喚醒的結果不明，其中 {r.unsure} 個事件等 {p['monitor']['wake_retry_minutes']} 分鐘到了再看要不要重送")
    if r.wake:
        code = wake(p, logs, r, clock, end) or code
    elif r.left:
        print("還不用喚醒")
    if text := r.unattended(coordinator.heartbeat(logs)):
        print(text)
    return code


def cmd_run(args) -> int:
    p = args.p()
    logs = p.claim()
    sys.stdout.reconfigure(line_buffering=True)  # 導到日誌檔時，被強制結束也看得到做到哪
    limit = p["monitor"]["round_seconds"]
    if limit < RESERVE + 15:
        raise DevflowError(f"monitor.round_seconds 至少 {RESERVE + 15}：要放得下抓快照、讀畫面與送字", SETUP)
    end = time.monotonic() + limit
    alarm = getattr(signal, "SIGALRM", None)
    SIGNALS.listen(*STOPS, "SIGALRM")
    if alarm:  # Windows 沒有；那裡只有每個呼叫各自的時限
        signal.alarm(limit)
    try:
        with only_one(logs) as other:
            if other is not None:
                print(f"另一輪還在跑（{other}），這次什麼都不做")
                return OK
            return one_round(p, logs, args.now, end)
    except SystemExit:
        if alarm and SIGNALS.got == alarm:
            print(f"這一輪超過 {limit} 秒，中止；下一輪會接著處理")
            return PARTIAL
        raise
    except BrokenPipeError:
        raise
    except OSError as e:
        raise DevflowError(f"這一輪沒有做完（{e.strerror or type(e).__name__}：{e.filename or logs}）；下一輪會接著處理", SETUP) from None
    finally:
        if alarm:
            signal.alarm(0)
