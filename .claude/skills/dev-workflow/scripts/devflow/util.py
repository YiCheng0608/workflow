"""各模組共用：錯誤、時間、鎖、原子寫入。"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path

# 結束碼（全工具一致；10～13 沿用 stock-lab patrol 的意義）
OK = 0
REFUSED = 1  # 前提不符，什麼都沒做
SETUP = 2  # 設定、環境或檔案讀不到
PARTIAL = 3  # 已開始動作後某一步失敗
AC_OPEN = 5
HANDOFF, VACANCY, UNSYNCED, RESEARCH = 10, 11, 12, 13
USAGE = 64


class DevflowError(Exception):
    """給使用者看的錯誤；code 是結束碼。"""

    def __init__(self, message: str, code: int = REFUSED):
        super().__init__(message)
        self.code = code


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(text) -> float | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        return None
    return when.timestamp()


def parse_now(text: str | None) -> float:
    if not text:
        return time.time()
    value = epoch(text)
    if value is None:
        raise DevflowError(f"--now 要是帶時區的 ISO 時間：{text}", USAGE)
    return value


_OFFSET = re.compile(r"([+-])(\d{2}):(\d{2})")


def zone(name: str) -> tzinfo:
    """IANA 名稱或 +08:00。"""
    if m := _OFFSET.fullmatch(name):
        delta = timedelta(hours=int(m[2]), minutes=int(m[3]))
        return timezone(-delta if m[1] == "-" else delta)
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:
        raise DevflowError(
            f"時區 {name} 讀不到（主機沒有時區資料時改寫固定時差，例如 +08:00）", SETUP
        ) from None


def one_line(text, width: int = 80) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= width else text[: width - 1] + "…"


def first_line(body) -> str:
    return ((body or "").lstrip("\ufeff").strip().splitlines() or [""])[0]


def read_text(path: Path, what: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise DevflowError(f"{what}讀不到：{path}（{e}）", SETUP) from None


def read_json(path: Path, what: str):
    try:
        return json.loads(read_text(path, what))
    except ValueError as e:
        raise DevflowError(f"{what}不是有效的 JSON：{path}（{e}）", SETUP) from None


def write_atomic(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def unwritable(folder: Path) -> str:
    """寫不進去的原因；"" 是可寫。真的建一個暫存檔再刪掉，因為沙箱的限制不會反映在權限位元。
    folder 還不存在時看最近的上層。"""
    place = Path(folder)
    try:
        while not place.is_dir() and place.parent != place:
            place = place.parent
        fd, name = tempfile.mkstemp(prefix=".devflow-probe-", dir=place)
        os.close(fd)
        os.unlink(name)
    except OSError as e:
        return e.strerror or type(e).__name__
    return ""


def write_json(path: Path, value) -> None:
    write_atomic(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def read_lines(path: Path) -> tuple[list[dict], list[int]]:
    """JSONL 的每一列，與讀不懂的列號；檔不存在是空的。"""
    rows, bad = [], []
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return rows, bad
    except OSError as e:
        raise DevflowError(f"讀不到 {path}（{e}）", SETUP) from None
    for number, line in enumerate(raw.split(b"\n"), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            row = None
        if isinstance(row, dict):
            rows.append(row)
        else:
            bad.append(number)
    return rows, bad


def append_lines(path: Path, rows: list[dict]) -> None:
    """追加；前一次只寫了半列時先換行，只損失那半列。"""
    if not rows:
        return
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8")
    with open(path, "ab+") as f:
        if f.seek(0, os.SEEK_END):
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                text = b"\n" + text
        f.write(text)
        f.flush()
        os.fsync(f.fileno())


@contextmanager
def locked(folder: Path, name: str, wait: float = 5.0, stale: float = 60.0):
    """以 O_EXCL 建鎖檔；拿不到就 SETUP 結束、不寫。當掉留下的鎖過 stale 秒後收回。"""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f".{name}.lock"
    end = time.monotonic() + wait
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - path.stat().st_mtime > stale:
                    path.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() > end:
                raise DevflowError(f"鎖 {path} 一直被占用，未寫入", SETUP) from None
            time.sleep(0.05)
    try:
        os.close(fd)
        yield
    finally:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def run(argv: list[str], cwd: Path | None = None, timeout: float = 120) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise DevflowError(f"執行失敗：{argv[0]}（{e}）", SETUP) from None


def by_hand(p, refuse: list[str], items: list[str]) -> list[str]:
    """stock-lab 只靠人守的規則：預設回傳成提醒；strict 時併進 refuse，和其他拒絕理由一起擋。"""
    if p["strict"]:
        refuse += items
        return []
    return items


def remind(items: list[str]) -> None:
    """人工核對：只印出來，不影響 exit 碼。"""
    for text in items:
        print(f"人工核對（不擋）：{text}")
