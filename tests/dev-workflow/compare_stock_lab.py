#!/usr/bin/env python3.12
"""把 stock-lab 自己的檢查和這份實作拿同一批輸入比對：python3.12 tests/dev-workflow/compare_stock_lab.py <stock-lab 目錄>。

只讀 stock-lab、不寫任何檔（-B 不留快取）。預設設定的答案要完全一樣；strict 只能多擋、不能少擋，多擋的要是列明的兩類。"""

import importlib.util
import itertools
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
LAB = Path(sys.argv[1]).resolve()
SKILL = Path(__file__).resolve().parents[2] / ".claude" / "skills" / "dev-workflow"
sys.path.insert(0, str(SKILL / "scripts"))
from devflow import close, intake, research, review  # noqa: E402
from devflow.config import Project  # noqa: E402


def load(path):
    sys.path.insert(0, str((LAB / path).parent))
    spec = importlib.util.spec_from_file_location("lab_" + Path(path).stem, LAB / path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    sys.path.pop(0)
    return module


def project(box, strict=False):
    box.mkdir(exist_ok=True)
    (box / ".devflow").mkdir()
    data = json.loads((SKILL / "assets" / "profiles" / "stock-lab.json").read_text(encoding="utf-8"))
    data["strict"] = strict
    (box / ".devflow" / "workflow.json").write_text(json.dumps(data), encoding="utf-8")
    return Project(box, {**os.environ, "HOME": str(box)})


def reuse(lab, box):
    """審查後的 commit 排列組合：stock-lab 的「只等合併」和這裡的沿用審查，答案要一樣。"""
    p, clock = project(box), itertools.count(1700000000)
    github, person = ("GitHub", "noreply@github.com"), ("t", "t@example.com")

    def git(*args, who=person):
        at = f"{next(clock)} +0000"
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_AUTHOR_DATE": at,
               "GIT_COMMITTER_NAME": who[0], "GIT_COMMITTER_EMAIL": who[1], "GIT_COMMITTER_DATE": at}
        return subprocess.run(["git", *args], cwd=box, env=env, check=True, capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()

    git("init", "-q")
    tree = git("hash-object", "-w", "-t", "tree", "--stdin")

    def commit(*parents, who=person):
        return git("commit-tree", tree, "-m", "x", *(a for x in parents for a in ("-p", x)), who=who)

    root = commit()
    reviewed, base = commit(root), root
    chains = [((), reviewed)]
    kinds = {"update-branch": lambda h, b: commit(h, b, who=github), "本機併主線": lambda h, b: commit(h, b),
             "一般 commit": lambda h, b: commit(h), "GitHub 網頁 commit": lambda h, b: commit(h, who=github),
             "GitHub 併別的分支": lambda h, b: commit(h, commit(root), who=github)}
    for depth in range(3):
        base = commit(base)
        chains += [((*names, k), make(h, base)) for names, h in chains if len(names) == depth for k, make in kinds.items()]
    git("update-ref", "refs/remotes/origin/master", base)
    said = {"body": f"review：可合併，必修 0 項（head `{reviewed}`）。\n\n{sys.modules['coordinator_json'].COORDINATOR_MARK}", "url": "u"}
    wrong, kept = [], 0
    for names, head in chains:
        rows = [r.split("|") for r in git("log", "--reverse", "--date-order", "--format=%H|%P|%cn|%ce", f"origin/master..{head}").splitlines()]
        nodes = [{"commit": {"oid": o, "parents": {"totalCount": len(up.split())}, "committer": {"name": n, "email": e}}} for o, up, n, e in rows]
        old = lab.merge_only({"number": 9, "comments": {"nodes": [said]}, "commits": {"nodes": nodes, "totalCount": len(nodes)}}, [])
        new = review.covers(p, {"headRefOid": head, "baseRefName": "master"}, reviewed)
        kept += new
        if isinstance(old, lab.Verdict) != new:
            wrong.append(("沿用審查", names, old, new))
    print(f"沿用審查 {len(chains)} 種：沿用 {kept}，拒絕 {len(chains) - kept}")
    return wrong, len(chains)


def more_ac(promises, p, q):
    """原比對之外的 AC 寫法：字樣、理由、清單格式，與結案時承諾涵蓋哪幾條。"""
    wrong, total, extra = [], 0, 0
    words = ["跑測試", "部署後 3 個工作日", "滿 5 個工作日", "上線後第一個工作日", "上線後第一個交易日", "上線後的下一個交易日", "合併後。第一個交易日", "讀回；下一個交易日",
             "部署後，隔天", "自然流量；部署後讀回", "不滿一週", "部署後第二個交易日", "部署後兩週"]
    reasons = ["", "等待理由：", "等待理由：<硬體>", "**等待理由：**硬體", "**等待理由**：<哪一種與說明>", "等待理由:硬體", "\n- 等待理由：硬體", "\n- **等待理由**：硬體",
               "\n- 別的\n  等待理由：硬體", "\n接續\n  等待理由：硬體", "\n# 節\n等待理由：硬體", "\n  - [ ] AC-3：等待理由：硬體", "\n等待理由： **硬體**"]
    ticks = ["- [ ] AC-1：", "* [ ] AC-1：", "- [ ] **AC-1**：", "- [ ] AC1：", "-  [ ] AC-1：", "\t- [ ] AC-01：", "- [X] AC-1：", "- AC-1："]
    for tick, text, why in itertools.product(ticks, words, reasons):
        total += 1
        body = f"{tick}{text}{why}\n- [ ] AC-2：x\n"
        old, new, hard = [f"AC-{n}（「{w}」）" for n, w in promises.waiting_ac(body)], intake.waiting(p, body), intake.waiting(q, body)
        extra += len(hard) > len(old)
        if old != new or not set(old) <= set(hard):
            wrong.append(("當日驗收", body, old, new, hard))
    said = ["", "AC-1", "AC-2 讀回", "AC-10", "AC-1～3", "AC-1~AC-3", "AC-3～1", "AC-3～AC-1", "AC-1 ~ 12/24 讀回", "AC-1～2:30", "AC-1 ~ 3.5", "AC-1 ~30 分鐘", "AC-1～AC-30", "AC1", "AC-1 ～ 2-3", "AC-1、AC-3"]
    lines = ["- [ ] AC-{}：x", "- [x] AC-{}：x", "- [ ] ~~AC-{}：x~~", "  - [ ] AC-{}：x", "* [ ] AC-{}：x", "- [ ] **AC-{}**：x"]
    for a, b, c, text in itertools.product(lines, lines, lines, said):
        total += 1
        body = "\n".join(x.format(n) for n, x in enumerate((a, b, c), 1))
        old = promises.uncovered_ac(body, 5, [{"issue": 5, "text": text}])
        new, hard = close.uncovered(p, body, [text]), close.uncovered(q, body, [text])
        extra += len(hard) > len(old)
        if old != new or not set(old) <= set(hard):
            wrong.append(("結案承諾", body, text, old, new, hard))
    return wrong, total, extra


def by_people():
    """SOURCE_MAP 說「只靠人守」的列，GUARDRAILS 的強制手段欄要仍是「無」；有人補了檢查就要跟著改。"""
    rows = [[x.strip() for x in line.split("|")] for line in (LAB / "docs" / "GUARDRAILS.md").read_text(encoding="utf-8").splitlines() if line.startswith("| ")]
    wrong = []
    for start in ("AC 證據是命令與輸出", "獨立 review 寫出變更安全", "worktree 外暫存目錄", "同類錯誤第二次發生", "研究結論的文字不比判定強", "Issue／PR 留言第一行標類型"):
        found = [r[2] for r in rows if len(r) > 3 and r[1].startswith(start)]
        if len(found) != 1 or not found[0].startswith("無"):
            wrong.append(("只靠人守的列", start, found))
    return wrong


def main():
    checks, promises, topics = load("tools/ci/checks.py"), load("tools/ops/commitments.py"), load("tools/research/topic_index.py")
    wrong, total, stricter = [], 0, {"只寫「通過」": 0, "上線後": 0}
    with tempfile.TemporaryDirectory() as folder:
        p, q = project(Path(folder) / "a"), project(Path(folder) / "b", strict=True)
        more, extra, hard = more_ac(promises, p, q)
        wrong += more
        tracked = [x for x in checks.git("ls-files", "-z").decode().split("\0") if x]
        for x in tracked:
            total += 1
            old = 1 if checks.high_risk([x]) else 2 if checks.needs_issue([x]) else 3
            if intake.triage(p, [x])[0] != old or bool(checks.screenshot_paths([x])) != intake.matches(x, p["review"]["screenshot_paths"]):
                wrong.append(("路徑分類", x))

        heads = ["", "Closes #5\n", "<!-- Closes #5 -->\n", "closes  #5\n", "Fixes #5\n"]
        results = ["", "## AC 逐條結果\n", "- [x] AC 逐條結果：\n  - AC-1：\n  - AC-2：`x` 3 passed\n", "- AC 逐條結果\n  - AC-1：\n    - 輸出 5\n",
                   "### AC 逐條結果\n1. **AC-1**：https://e/1\n## 下一節\n- AC-2：\n", "- AC 逐條結果：\n  - AC-1：通過\n"]
        memories = ["", "- 會過期的記憶：\n", "- 會過期的記憶：無\n", "- **會過期的記憶**：<!-- x -->\n", "- 會過期的記憶：\n  - a.md 刪\n"]
        shots = ["", "![a](b)\n"]
        paths = [["docs/a.md"], ["backend/app/x.py"], ["frontend/src/a.tsx"], ["frontend/src/a.test.tsx"], ["tools/ops/x.sh"], ["tools/a.ps1", "tools/b/c.ps1"]]
        commits = [{}, {"a" * 40: "Fix #3"}, {"a" * 40: "resolves: #3"}, {"a" * 40: "prefix #3"}]
        for h, r, m, s, path, c, label in itertools.product(heads, results, memories, shots, paths, commits, ([], ["independent-review"])):
            total += 1
            args = (h + "\n" + r + "\n## 欄位\n" + m + s, path, label, c)
            old = {e[0] for e in checks.pr_errors(*args)}
            found, tight = review.pr_problems(p, *args), review.pr_problems(q, *args)
            if {e[0] for e in found} != old:
                wrong.append(("PR 規則", args, old, found))
            if {e[0] for e in tight} != old:
                if [e for e in tight if "不算" not in e] == found and review.pr_reminders(p, args[0]):
                    stricter["只寫「通過」"] += 1  # stock-lab 由統籌審；預設提醒，嚴格模式擋
                else:
                    wrong.append(("PR 規則（嚴格）", args, old, tight))

        phrases = ["跑測試", "部署後一週沒有錯誤", "部署後第一個交易日讀回", "自然流量", "滿 20 個交易日", "未滿 5 天", "不滿 5 天", "上線後 3 天", "部署後讀回",
                   "下一個交易日合併後讀回", "部署後幾天", "隔日讀回", "隔一個交易日讀回", "第一個交易日的資料", "滿５日", "滿 N 天", "部署後手動跑一次", "部署後第 3 個交易日"]
        reasons = ["", "等待理由：來源還沒公布", "\n  等待理由：硬體", "\n  - 等待理由：前瞻紀錄", "等待理由：<哪一種與說明>", "\n\n等待理由：硬體", "\n**等待理由**：硬體"]
        ticks = ["- [ ] AC-1：", "- [x] AC-1：", "- [ ] ~~AC-1：", "  - [ ] AC-1："]
        for t, text, why in itertools.product(ticks, phrases, reasons):
            total += 1
            body = f"{t}{text}{why}\n- [ ] AC-2：x\n"
            old, new, tight = [f"AC-{n}（「{w}」）" for n, w in promises.waiting_ac(body)], intake.waiting(p, body), intake.waiting(q, body)
            if old != new:
                wrong.append(("當日驗收", body, old, new))
            if not old and tight and text.startswith("上線後"):
                stricter["上線後"] += 1  # 預設提醒，嚴格模式和「部署後」同樣看待
            elif old != tight:
                wrong.append(("當日驗收（嚴格）", body, old, tight))

        lexicon = topics.load(topics.LEXICON, LAB)
        p.data["research"]["synonyms"] = lexicon
        index = topics.load(topics.INDEX, LAB)
        index = index["entries"] if isinstance(index, dict) else index
        for e in index:
            total += 1
            if topics.concepts(e["mechanism"], lexicon) != frozenset(research.concepts(p, e["mechanism"]) & set(lexicon)):
                wrong.append(("題目概念", e["id"], sorted(topics.concepts(e["mechanism"], lexicon)), sorted(research.concepts(p, e["mechanism"]))))
        rows = [e for e in index if e["kind"] in ("假設", "不登記的候選")]
        for i, e in enumerate(rows[::6]):  # 每 6 筆取 1，約 1 分鐘內跑完
            other = rows[(i * 7 + 3) % len(rows)]["mechanism"]
            for mechanism in (e["mechanism"], other[:12], "完全沒有列過的東西"):
                total += 1
                topic = {"title": "t", "kind": "假設", "mechanism": mechanism, "data": "x", "keywords": ["甲乙", "丙丁"]}
                if topics.judge(topic, rows, lexicon, lambda _: [])[0] != research.compare(p, topic, rows)[0]:
                    wrong.append(("重複比對", e["id"], mechanism))
    with tempfile.TemporaryDirectory() as folder:
        more, n = reuse(load("tools/ops/slots.py"), Path(folder))
        wrong, total = wrong + more, total + n
    wrong += by_people()
    for w in wrong[:15]:
        print("不同：", w)
    print(f"原比對 {total} 筆、追加 AC 寫法 {extra} 筆：預設設定和 stock-lab 不同 {len(wrong)}")
    print(f"strict 多擋：原比對 {sum(stricter.values())}（{'、'.join(f'{k} {v}' for k, v in stricter.items())}），追加 {hard}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
