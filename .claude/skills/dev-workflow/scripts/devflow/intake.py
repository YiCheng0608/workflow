"""需求與驗收：分流、Issue 本文檢查、任務檔檢查。"""

from __future__ import annotations

import fnmatch
import re
import subprocess
from pathlib import Path

from . import slots, snapshot
from .util import AC_OPEN, OK, REFUSED, USAGE, DevflowError, read_text, remind

AC_LINE = re.compile(r"^\s*[-*]\s+\[([ xX])\]\s+(?!~~)(?:\*\*)?AC-?(\d+)", re.M)
# stock-lab 的寫法（commitments.py 的 AC_OPEN）：程式只認這種；AC_LINE 多收粗體、* 與 AC2，給計數、提醒與嚴格模式用。
OPEN_LINE = re.compile(r"^[ \t]*- \[ \] AC-(\d+)(?!\d)", re.M)
ANY_LINE = re.compile(r"^[ \t]*- \[[ xX]\] (?:~~)?AC-(\d+)(?!\d)", re.M)


def matches(path: str, patterns: list[str]) -> bool:
    """「/」結尾是目錄；有 * 只在同一層比（樣式不含 / 時比檔名）；! 開頭是排除。"""
    def one(pattern: str) -> bool:
        if pattern.endswith("/"):
            return path.startswith(pattern)
        if "*" in pattern:
            if "/" not in pattern:
                return fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pattern)
            return path.count("/") == pattern.count("/") and fnmatch.fnmatchcase(path, pattern)
        return path == pattern
    return any(one(x) for x in patterns if x[0] != "!") and not any(one(x[1:]) for x in patterns if x[0] == "!")


def triage(p, paths: list[str]) -> tuple[int, str]:
    r = p["review"]
    if risky := [x for x in paths if matches(x, r["high_risk_paths"])]:
        return 1, f"完整流程：Issue、AC、worktree、PR，加 {r['independent_review_label']} label 並獨立審查（高風險：{'、'.join(risky[:3])}）"
    if product := [x for x in paths if matches(x, r["product_paths"])]:
        return 2, f"要 Issue、AC、worktree 與 PR；小任務統籌可自做（產品：{'、'.join(product[:3])}）"
    if not r["product_paths"]:
        return 2, "還沒設 review.product_paths，分不出產品與文件，先當產品：要 Issue、AC、worktree 與 PR（D doctor 會說怎麼設）"
    return 3, "文件、流程或純測試：可免 Issue，仍要 PR 與 CI；統籌可自做"


def ac(body: str) -> dict[int, bool]:
    """AC 編號 → 勾了沒；劃掉的不算。"""
    out: dict[int, bool] = {}
    for tick, n in AC_LINE.findall(body or ""):
        out[int(n)] = out.get(int(n), True) and tick != " "
    return out


def open_ac(p, body: str) -> list[int]:
    """沒勾也沒劃掉的 AC，結案用。"""
    found = [int(n) for n in OPEN_LINE.findall(body or "")]
    if p["strict"]:
        found += [n for n, ticked in ac(body).items() if not ticked]
    return list(dict.fromkeys(found))


def _waits(p, body: str, strict: bool) -> dict[int, str]:
    """未勾、當日驗不完、又沒寫等待理由的 AC → 說明。strict=False 和 stock-lab 的 waiting_ac 逐字相同。"""
    word = re.escape(p.text("wait_reason").rstrip("：:"))
    blank = "<" if strict else re.escape(p.text("wait_reason_blank"))
    reason = re.compile(rf"{word}\**[：:](?!\**[ \t]*{blank})\**[ \t]*[^\s*]")
    stop = re.compile(rf"[ \t]*$|[-*] (?!\**{word})|#|[ \t]*- \[[ xX]\] (?:~~)?AC-{'?' if strict else ''}\d")
    keys = ("strict_wait_patterns", "strict_wait_next_patterns") if strict else ("wait_patterns", "wait_next_patterns")
    always, following = ("|".join(p.text(k)) for k in keys)
    find = lambda pattern, text: re.search(pattern, text) if pattern else None  # noqa: E731
    out, lines = {}, (body or "").splitlines()
    for i, text in enumerate(lines):
        m = AC_LINE.match(text) if strict else OPEN_LINE.match(text)
        if not m or (strict and m[1] != " "):
            continue
        end = i + 1
        while end < len(lines) and not stop.match(lines[end]):
            end += 1
        block = "\n".join(lines[i:end])
        words = find(always, block)
        if not words:
            words = next((w for s in re.split(r"[。；;\n]", block) if any(a in s for a in p.text("wait_after_words")) and (w := find(following, s))), None)
        if words and not reason.search(block):
            n = int(m[2] if strict else m[1])
            out.setdefault(n, f"AC-{n}（「{words[0]}」）")
    return out


def waiting(p, body: str) -> list[str]:
    """會擋派工的：預設和 stock-lab 相同；嚴格模式再加上 strict_wait_patterns 等較寬的字樣。"""
    found = _waits(p, body, False)
    return list(({**_waits(p, body, True), **found} if p["strict"] else found).values())


def section(body: str, title: str) -> str | None:
    m = re.search(rf"^##+\s*{re.escape(title)}[^\n]*\n(.*?)(?=^##+\s|\Z)", re.sub(r"<!--.*?-->", "", body or "", flags=re.S), re.S | re.M)
    return m[1].strip() if m else None


def _filled(p, body: str, label: str) -> bool:
    """同一行有字，或下面接著清單。依賴只讀同一行（slots.waits 也是），不收清單。"""
    lines = body.splitlines()
    i = next((i for i, l in enumerate(lines) if re.match(rf"[-* ]*{re.escape(label)}", l)), None)
    if i is None:
        return False
    if re.split(r"[：:]", lines[i], maxsplit=1)[-1].strip():
        return True
    if label == p.text("dependency_field"):
        return False
    below = next((l for l in lines[i + 1:] if l.strip()), "")
    m = re.match(r"(\s*)(?:[-*]|\d+[.)])\s+(\S.*)", below)
    own = re.match(r"(\s*)([-*]\s)?", lines[i])
    if not m or (own[2] and len(m[1]) <= len(own[1])):  # 標籤自己是列點時，下一個同層列點不是它的內容
        return False
    return not any(m[2].startswith(x) for x in p.text("issue_fields"))


def _fields(p, body: str) -> list[str]:
    out = []
    for title in p.text("issue_sections"):
        text = section(body, title)
        if not text:
            out.append(f"缺「{title}」")
    for label in p.text("issue_fields"):
        if not _filled(p, body or "", label):
            out.append(f"「{label.rstrip('：')}」沒有填（沒有就寫「無」）")
    return out


def issue_problems(p, body: str) -> list[str]:
    """會擋派工的。預設只有 stock-lab 的 dispatch.sh 會擋的那一種：當日驗不完的 AC。"""
    out = [*_fields(p, body), *_shape(body)] if p["strict"] else []
    if late := waiting(p, body):
        out.append(f"{'、'.join(late)} 當日驗不完：改成合併或部署當天做得完的驗法，真的只能等就在那條寫「{p.text('wait_reason')}<硬體、來源還沒公布或前瞻紀錄，與說明>」")
    return out


def _shape(body: str) -> list[str]:
    found = ac(body)
    out = [] if 3 <= len(found) <= 5 else [f"AC 要 3～5 條，現在 {len(found)} 條"]
    return out + [f"AC-{n} 沒有內容" for n in found if not re.search(rf"AC-?{n}\b(?:\*\*)?\s*[：:]\s*(?![-*]\s+\[|#+\s)\S", body)]


def issue_reminders(p, body: str) -> list[str]:
    """stock-lab 由人核對的本文規則：預設只提醒，不影響 exit 碼；嚴格模式改由 issue_problems 擋。"""
    if p["strict"]:
        return []
    base = _waits(p, body, False)
    late = [text for n, text in _waits(p, body, True).items() if n not in base]
    return _fields(p, body) + _shape(body) + ([f"{'、'.join(late)} 可能當日驗不完"] if late else [])


def whitelist(p, text: str) -> list[str]:
    """任務檔「白名單」列的路徑：反引號裡的，或每個列點開頭的那個字。"""
    body = section(text, p.text("whitelist_section")) or ""
    found = re.findall(r"`([^`\n]+)`", body) or re.findall(r"^\s*[-*]\s+(\S+)", body, re.M)
    return list(dict.fromkeys(x.removeprefix("./") for x in found))


def task_problems(p, number: int, issue_body: str, path: Path) -> tuple[list[str], list[str], str]:
    """(會擋的, 人工核對的, 內容)；stock-lab 的 dispatch.sh 只擋讀不到、空檔與目錄名的字元。"""
    text = read_text(path, "任務檔")
    bad, out = [] if text.strip() else ["是空的"], []
    repo = p["github_repo"]
    if not re.search(rf"https://github\.com/{re.escape(repo)}/issues/{number}(?!\d)", text):
        out.append(f"沒有 Issue 連結（https://github.com/{repo or '<github_repo>'}/issues/{number}）")
    want = p.text("ac_count").format(count=len(ac(issue_body)))
    if want not in text:
        out.append(f"要寫「{want}」，和 Issue 本文一致")
    if left := re.findall(r"<[^<>\n]*[\u4e00-\u9fff][^<>\n]*>", re.sub(r"`[^`]*`", "", text)):
        out.append(f"還有沒填的 {left[0]}")
    for title in p.text("task_sections"):
        if not section(text, title):
            out.append(f"缺「{title}」")
    if not whitelist(p, text):
        out.append("白名單沒有列路徑（用反引號或列點）")
    if re.search(r'["$`%!\']', str(path.parent)):
        bad.append(f"目錄名不能有引號、$、反引號、% 或 !：{path.parent}")
    return bad, out, text


def changed(p, base: str, head: str = "HEAD") -> list[str]:
    done = subprocess.run([p.tool("git"), "diff", "--name-only", "-z", f"{base}...{head}"], cwd=p.root, capture_output=True)
    if done.returncode:
        raise DevflowError(f"git diff {base}...{head} 失敗：{done.stderr.decode('utf-8', 'replace').strip()}")
    return [x for x in done.stdout.decode("utf-8", "replace").split("\0") if x]


def cmd_triage(args) -> int:
    p = args.p()
    paths = args.path or changed(p, args.base or p.base_ref)
    if not paths:
        raise DevflowError("沒有要判斷的路徑", USAGE)
    level, text = triage(p, paths)
    print(f"第 {level} 類：{text}")
    return OK


def cmd_issue(args) -> int:
    p = args.p()
    body = read_text(Path(args.body_file), "Issue 本文") if args.body_file else snapshot.load(p, args.now).need().issue(args.number or 0).get("body") or ""
    found = issue_problems(p, body)
    for text in found:
        print(f"- {text}")
    remind(issue_reminders(p, body))
    print("Issue 可派工" if not found else f"還有 {len(found)} 項要補")
    return AC_OPEN if waiting(p, body) else REFUSED if found else OK


def register(sub) -> None:
    c = sub.add_parser("triage", help="依改到的路徑判斷要不要 Issue、獨立審查")
    c.add_argument("path", nargs="*", help="相對專案根目錄的路徑；不給就讀目前 branch 的 diff")
    c.add_argument("--base")
    c.set_defaults(run=cmd_triage)
    c = sub.add_parser("issue-check", help="檢查任務 Issue：欄位、3～5 條 AC、當日可驗收")
    where = c.add_mutually_exclusive_group(required=True)
    where.add_argument("--body-file")
    where.add_argument("--number", type=int)
    c.set_defaults(run=cmd_issue)
