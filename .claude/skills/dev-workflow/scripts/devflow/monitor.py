"""events run：跑完一輪。抓快照、記事件，該叫醒統籌時讀畫面、送一行固定短訊、記結果。

只跑一輪就結束，不常駐；要定時跑由使用者自己設排程（references/platforms.md）。
同時只有一輪：logs/.round.lock 由作業系統鎖住，程序不管怎麼結束都會放開。
動手前先寫一列「結果不明」的喚醒，送完再寫結果。中途被打斷，或結果寫不進去時，那一列就是最後一筆：
下一輪不會馬上重送同一批，過了 monitor.wake_retry_minutes 還沒處理才再送一次。"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager

from . import coordinator, events, snapshot, talk
from .snapshot import SIGNALS, STOPS
from .util import OK, PARTIAL, SETUP, DevflowError, append_lines, iso, locked

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

LOCK = ".round.lock"
READ_SECONDS = 15
SEND_SECONDS = 45  # send_command 自己最多等 30 秒看有沒有開始回合
RESERVE = READ_SECONDS + SEND_SECONDS + 15  # 抓快照之後要留給喚醒與記錄的時間
SENT, NOT_SENT, UNSURE = "sent", "not_sent", "unsure"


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


def _error(doc: dict) -> tuple[str, object]:
    """（錯誤代碼, 有沒有動到 terminal）；不印 Orca 的其他內容。"""
    error = doc.get("error") if isinstance(doc.get("error"), dict) else {}
    data = error.get("data") if isinstance(error.get("data"), dict) else {}
    return str(error.get("code") or "沒有代碼")[:60], data.get("effectsApplied")


def look(p, terminal: str) -> str:
    """現在不能送字的原因；"" 是可以。"""
    try:
        talk.send_command(terminal, "")  # 只核對 handle 的寫法
        doc, why = call(p, events.read_command(terminal), READ_SECONDS)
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
    """（結果, 說明）。Orca 明說沒有送進去的才算沒送；其他失敗都可能已經送到。"""
    doc, why = call(p, talk.send_command(terminal, text), SEND_SECONDS)
    if why:
        return UNSURE, why
    if doc.get("ok") is True:
        return SENT, ""
    code, applied = _error(doc)
    if applied is False or applied is None and code == "agent_prompt_blocked":
        return NOT_SENT, "停在權限或信任確認框，只有使用者能選" if code == "agent_prompt_blocked" else f"Orca 沒有送出（{code}）"
    return UNSURE, f"Orca 回報失敗（{code}）"


def begin(p, logs, r: events.Round, now: float) -> tuple[str, int]:
    """寫下「結果不明」的喚醒，回傳（要送的短訊, 涵蓋到哪個 seq）。這時才發現都處理完了就不送。"""
    with SIGNALS, locked(logs, "events"):
        again = events.Round(p, events.Queue(logs), r.new, now)
        if not again.wake:
            return "", 0
        append_lines(logs / events.EVENTS, [events.wake_row(now, False, again.queue.seq, "開始喚醒，還沒有結果", unsure=True)])
        return again.notice(), again.queue.seq


def failing(logs) -> str:
    """連續幾次沒送成、從什麼時候起；只有一次時是 ""。一次喚醒的「結果不明」與結果是同一個 at，只算一次。"""
    with locked(logs, "events"):
        rows = events.Queue(logs).wakes
    tail = []
    for row in reversed(rows):
        if row["ok"]:
            break
        tail.append(row["at"])
    count = len(set(tail))
    return f"從 {tail[-1]} 起連續 {count} 次沒有送成" if count > 1 else ""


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
    if end - time.monotonic() < READ_SECONDS + SEND_SECONDS:
        print("這一輪剩下的時間不夠讀畫面與送字，留給下一輪")
        return PARTIAL
    now = clock()
    text, upto = begin(p, logs, r, now)
    if not text:
        print("事件剛剛處理完了，不用喚醒")
        return OK
    # 讀到可以送的畫面之後馬上送，中間不做別的事
    why = look(p, terminal)
    result, why = (NOT_SENT, why) if why else send(p, terminal, text)
    retry = p["monitor"]["wake_retry_minutes"]
    if result == UNSURE:
        print(f"不確定有沒有送到：{why}。{retry} 分鐘內不重送同一批，之後還沒處理才再送一次")
        return PARTIAL
    said = f"已送出：{text}" if result == SENT else f"沒有送字：{why}。要通知的內容：{text}"
    try:
        with SIGNALS, locked(logs, "events"):
            append_lines(logs / events.EVENTS, [events.wake_row(now, result == SENT, upto, why)])
    except (OSError, DevflowError) as e:
        print(f"{said}\n這個結果沒有記下來（{e}）。{retry} 分鐘內不重送同一批，之後還沒處理會再送一次")
        return PARTIAL
    print(f"{said}\n" + (f"已通知到 seq {upto}" if result == SENT else "喚醒失敗已記"))
    if result == SENT:
        return OK
    if text := failing(logs):
        print(f"待使用者：{text}，請到統籌的 terminal 看一下")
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
