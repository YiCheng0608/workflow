"""結案：全部前提成立才清理。預設只檢查；--apply 才刪本機的 worktree、branch 與暫存目錄。

離開碼：1 前提不符，什麼都沒刪；3 開始刪之後某一步失敗；5 有 AC 沒勾也沒承諾。
Docker、看板、Issue、terminal 與記憶只印命令，不執行。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
from pathlib import Path

from . import access, commitments, coordinator, dispatch, intake, lesson, paths, review, slots, snapshot, talk
from .util import AC_OPEN, OK, PARTIAL, USAGE, DevflowError, by_hand, iso, remind, run, write_json

_NAME_END = r"[^\s/\\`'\"<>|（）()，。；、：:*\]]+"


def guard(p, folder: Path) -> str:
    """這個目錄為什麼不能刪；"" 才能。原樣與解析後的路徑都比。"""
    real = Path(os.path.realpath(folder))
    if real != Path(os.path.normpath(folder)):
        return f"路徑經過連結（實際是 {real}）"
    if not real.is_dir():
        return "不是目錄"
    home = Path(os.path.realpath(paths.home(p.env)))
    if real == home or real in home.parents:
        return "是家目錄或它的上層"
    keep = {"專案": p.root, "資料目錄": p.data_dir, "Skill": paths.skill_root(), "存證目錄": p.evidence_dir}
    keep.update({label: x for label, key in (("正式資料", "official_data"), ("備份目錄", "backup_dir"), ("發佈 checkout", "release_dir")) if (x := p.path(key))})
    keep.update({f"worktree {w.path}": Path(w.path) for w in slots.worktrees(p)})
    for label, x in keep.items():
        if paths.overlaps(real, Path(os.path.realpath(x))):
            return f"碰到{label}"
    if p.data_dir.name in real.parts:
        return "在資料目錄名底下"
    if any((x / ".git").exists() for x in real.parents):
        return "在 Git repo 裡"
    for here, folders, files in os.walk(real):
        if ".git" in folders or ".git" in files:
            return f"裡面有 Git repo（{here}）"
    return ""


def not_ours(p, issue: int, folder: Path) -> str:
    """看不出是這張單的暫存就不刪；"" 才能。目錄名（或家目錄底下的某一層上層）要帶 t<單號>、task-<單號> 或 issue-<單號>，例如 t5-logs、app-task-5；只有數字不算。"""
    home = Path(os.path.realpath(paths.home(p.env)))
    real = Path(os.path.realpath(folder))
    parts = real.relative_to(home).parts if home in real.parents else real.parts[-1:]
    if any(re.search(rf"(?:^|[-_.])(?:t|task[-_]?|issue[-_]?){issue}(?:$|[-_.])", x) for x in parts):
        return ""
    return f"名稱沒有 t{issue}，看不出是 #{issue} 的暫存；確定要刪就由使用者自己刪"


def sums(folder: Path) -> tuple[set[str], str]:
    """(SHA256SUMS 逐列驗過的路徑, 問題)。"""
    f = folder / "SHA256SUMS"
    if not f.is_file():
        return set(), f"沒有 {f}"
    ok = set()
    for n, text in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
        if not text.strip():
            continue
        m = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](.+)", text)
        name = m[2].removeprefix("./") if m else ""
        target = folder / name
        if not m or paths.is_absolute(name) or ".." in Path(name).parts:
            return ok, f"SHA256SUMS 第 {n} 行寫法不對"
        if target.is_symlink() or not target.is_file():
            return ok, f"存證缺 {name}"
        h = hashlib.sha256()
        with open(target, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        if h.hexdigest() != m[1].lower():
            return ok, f"存證 {name} 的雜湊不符"
        ok.add(name)
    return ok, "" if ok else "SHA256SUMS 是空的"


def evidence(p, issue: int, folders: list[Path], base_ref: str, texts: dict[str, str]) -> tuple[list[str], int]:
    """要刪的目錄裡被文件、Issue、PR 或留言提到、還沒搬進存證的第一層名稱。"""
    refs: dict[tuple[str, str], str] = {}
    for folder in folders:
        done = run([p.tool("git"), "grep", "-n", "-I", "-F", "-e", folder.name, base_ref, "--"], cwd=p.root)
        if done.returncode > 1:
            raise DevflowError(f"git grep 失敗，不能確認沒有被引用的檔：{done.stderr.strip()}")
        for where, text in {**texts, "文件": done.stdout}.items():
            for m in re.finditer(rf"(?<![\w.-]){re.escape(folder.name)}[/\\]({_NAME_END})", text):
                name = m[1].rstrip(".,;")
                if name and name != "task" and os.path.lexists(folder / name):
                    refs.setdefault((str(folder), name), where)
    if not refs:
        return [], 0
    store = p.evidence_dir / str(issue)
    kept, why = sums(store)
    out = [f"{where}提到 {folder}/{name}，{why or f'{store}/{name} 不在 SHA256SUMS'}"
           for (folder, name), where in refs.items() if why or not any(k == name or k.startswith(name + "/") for k in kept)]
    return out, len(refs)


def own_ci(snap, branch: str | None, sha: str) -> str:
    """這個 commit 自己最新一次 push CI 要綠；branch 是 None 時不管在哪個分支跑。"""
    rows = [r for r in snap.doc.get("runs", []) if r.get("headSha") == sha and (branch is None or r.get("headBranch", branch) == branch)]
    if not rows:
        return f"快照沒有{f' {branch} 上' if branch else ''} {sha[:7]} 的 CI"
    last = max(rows, key=lambda r: r.get("databaseId") or 0)
    if (last.get("status") or "").lower() != "completed":
        return f"{sha[:7]} 的 CI 還在跑"
    if (last.get("conclusion") or "").lower() != "success":
        return f"{sha[:7]} 的 CI 是 {last.get('conclusion')}"
    return ""


def merged_ci(p, snap, branch: str, sha: str) -> str:
    """merge commit 自己的 CI 要綠，分支最新的也不能是紅的。"""
    if why := own_ci(snap, branch, sha):
        return why + ("：先修主線，不能結案" if " 的 CI 是 " in why else "")
    if dispatch.base_ci(p, snap, branch)[0] == "red":
        return f"{branch} 最新的 CI 是紅的：先修主線，不能結案"
    return ""


def terminals(p, tree: Path) -> list[dict]:
    if p["dispatch"]["backend"] != "orca":
        return []
    done = run([p.tool("orca"), "terminal", "list", "--json"], cwd=p.root)
    try:
        listed = json.loads(done.stdout)["result"]["terminals"]
        return [t for t in listed if t.get("worktreePath") and os.path.realpath(t["worktreePath"]) == os.path.realpath(tree)]
    except (ValueError, KeyError, TypeError):
        raise DevflowError(f"讀不到 terminal 清單，不能確認沒有在用：{(done.stderr or done.stdout).strip()[:200]}") from None


def choose(p, issue: int, slug: str | None) -> slots.Worktree | None:
    trees = slots.tasks(p).get(issue, [])
    if slug:
        picked = [w for w in trees if w.branch == f"task/{issue}-{slug}" or Path(w.path).name == f"task-{issue}-{slug}"]
        stray = [w for w in trees if w not in picked and not re.match(rf"task/{issue}(?:-|$)", w.branch)]
        if stray:
            raise DevflowError(f"還有沒選到的 worktree：{'、'.join(w.path for w in stray)}")
        trees = picked
    if len(trees) > 1:
        raise DevflowError(f"#{issue} 有多個 worktree，用 --slug 選：{'、'.join(w.path for w in trees)}")
    return trees[0] if trees else None


def uncovered(p, body: str, promises: list[str]) -> list[int]:
    """沒勾、也沒有未兌現的承諾寫到的 AC；預設和 stock-lab 的 uncovered_ac 相同。"""
    last = max(map(int, intake.ANY_LINE.findall(body)), default=0)
    return [n for n in intake.open_ac(p, body) if not any(commitments.names_ac(x, n, last) for x in promises)]


def plan(p, args, logs) -> dict:
    snap = snapshot.load(p, args.now).need()
    issue = snap.issue(args.issue)
    tree = choose(p, args.issue, args.slug)
    if args.pr:
        pr = snap.pr(args.pr)
    else:
        prefix = tree.branch if tree else f"task/{args.issue}-{args.slug or ''}"
        found = [r for r in snap.rows("merged") if (r.get("headRefName") == prefix if tree or args.slug else (r.get("headRefName") or "").startswith(prefix))]
        if len(found) != 1:
            raise DevflowError(f"快照裡 #{args.issue} 有 {len(found)} 個已合併的 PR，用 --pr 指定")
        pr = found[0]
    out, soft = [], []
    base = pr.get("baseRefName") or ""
    if (pr.get("state") or "").upper() != "MERGED":
        out.append(f"PR #{pr['number']} 還沒合併")
    if not re.match(rf"task/{args.issue}(?:-|$)", pr.get("headRefName") or ""):
        out.append(f"PR #{pr['number']} 的分支 {pr.get('headRefName')} 不是 #{args.issue} 的")
    if base not in (p["base_branch"], *p["integration_branches"]):
        out.append(f"PR 進的分支不收：{base}")
    base_ref = f"{p['remote']}/{base}"
    sha = (pr.get("mergeCommit") or {}).get("oid") or ""
    if not sha:
        out.append("快照沒有 merge commit")
    else:
        if not slots.has_commit(p, sha) or not slots.is_ancestor(p, sha, base_ref):
            out.append(f"{sha[:7]} 不在本機的 {base_ref}：先 git fetch {p['remote']}")
        if why := merged_ci(p, snap, base, sha):
            out.append(why)
    for t, label in ((issue, f"Issue #{args.issue}"), (pr, f"PR #{pr['number']}")):
        if not t["comments_complete"]:
            out.append(f"未查完：{label} 的留言")
    if (issue.get("state") or "").upper() != "CLOSED":
        argv = ["gh", "issue", "close", str(args.issue), "--repo", p["github_repo"], "--comment", f"PR #{pr['number']}，merge commit {sha}"]
        soft.append("Issue 還沒關" + ("（進的不是預設分支，GitHub 不會自動關）" if base != p["base_branch"] else "") + "：" + shlex.join(argv))
    book = commitments.load(logs)
    mine = [c for c in book.open if c["issue"] == args.issue]
    left = uncovered(p, issue.get("body") or "", [c["text"] for c in mine])
    branches = []
    if tree:
        here = Path(os.path.realpath(tree.path))
        if tree.dirty is not False:
            out.append(f"{tree.path} 有沒 commit 的改動，或讀不了")
        if not slots.is_ancestor(p, tree.head, base_ref):
            out.append(f"{tree.path} 的 HEAD {tree.head[:7]} 不在 {base_ref}")
        cwd = Path(os.path.realpath(os.getcwd()))
        if cwd == here or here in cwd.parents or p.root.resolve() == here:
            out.append("不能在要刪的 worktree 裡結案，到管理 checkout 跑")
        for t in terminals(p, here):
            out.append(f"還有 terminal {t.get('handle')}（{t.get('title')}）：讀畫面確認閒置後 orca terminal close --terminal {t.get('handle')} --json")
        if tree.branch:
            branches.append(tree.branch)
    kept = []
    used = {w.branch for w in slots.worktrees(p) if not tree or w.path != tree.path}
    for name in slots.git(p, "for-each-ref", "--format=%(refname:short)", f"refs/heads/task/{args.issue}", f"refs/heads/task/{args.issue}-*").splitlines():
        if name in branches:
            continue
        if name in used or not slots.is_ancestor(p, name, base_ref):
            kept.append(name)
        else:
            branches.append(name)
    folders = [Path(os.path.normpath(Path(x) if Path(x).is_absolute() else Path.cwd() / x)) for x in args.extra_dir]
    own = Path(os.path.realpath(p.task_root)) / f"t{args.issue}"
    if own.is_dir() and own not in folders:
        folders.append(own)
    for f in folders:
        if why := guard(p, f) or not_ours(p, args.issue, f):
            out.append(f"不能刪 {f}：{why}")
    if not out:
        texts = {f"Issue #{args.issue} ": issue.get("body") or "", f"PR #{pr['number']} ": pr.get("body") or "",
                 "留言": "\n".join(c.get("body") or "" for c in issue["comments"] + pr["comments"] if talk.trusted(p, c) is not False)}
        lost, refs = evidence(p, args.issue, folders, base_ref, texts)
        if lost and not args.no_evidence_needed:
            out += lost
            out.append(f"照原名搬進 {p.evidence_dir / str(args.issue)}/、寫 SHA256SUMS；確定不留就加 --no-evidence-needed <理由>")
    else:
        refs = 0
    for r in [*lesson.unresolved(logs, args.issue), *lesson.unresolved(logs, pr["number"])]:
        soft.append(f"同類錯誤第二次還沒有檢查：{r['key']}（lesson prove 或 lesson task）")
    stuck = access.blocked([*access.git_dirs(p), *([Path(tree.path).parent] if tree and p["dispatch"]["backend"] == "git" else []), *(f.parent for f in folders)])
    if args.apply:
        out += stuck  # 刪到一半才失敗比較難收拾
    notes = by_hand(p, out, list(dict.fromkeys(soft)))
    notes += [] if args.apply else [f"{x}；--apply 會拒絕" for x in stuck]
    if out:
        raise DevflowError("未結案，什麼都沒刪：\n- " + "\n- ".join(dict.fromkeys(out)))
    if left:
        raise DevflowError("未結案，什麼都沒刪：" + "、".join(f"AC-{n}" for n in left) + " 沒勾，也沒有未兌現的承諾寫到它", AC_OPEN)
    return {"pr": pr, "base": base, "base_ref": base_ref, "merge": sha, "tree": tree, "branches": branches, "kept": kept,
            "folders": folders, "refs": refs, "promises": mine, "remind": notes,
            "unread": [n for n, ticked in intake.ac(issue.get("body") or "").items() if not ticked and n not in intake.open_ac(p, issue.get("body") or "")]}


def _remove(p, made: dict) -> tuple[list[str], str]:
    """照順序刪；每個目錄刪之前再過一次 guard，刪完讀回。"""
    done: list[str] = []
    try:
        if tree := made["tree"]:
            if p["dispatch"]["backend"] == "orca":
                got = run([p.tool("orca"), "worktree", "rm", "--worktree", f"path:{tree.path}", "--force", "--json"], cwd=p.root)
                if got.returncode:
                    raise DevflowError(f"orca worktree rm 失敗：{(got.stderr or got.stdout).strip()[:300]}")
            else:
                slots.git(p, "worktree", "remove", tree.path)
            slots.git(p, "worktree", "prune")
            if Path(tree.path).exists() or any(w.path == tree.path for w in slots.worktrees(p)):
                raise DevflowError(f"worktree 還在：{tree.path}")
            done.append(f"worktree {tree.path}")
        for name in made["branches"]:
            if slots.git(p, "for-each-ref", f"refs/heads/{name}"):  # orca 可能已經刪了
                if not slots.is_ancestor(p, name, made["base_ref"]):
                    raise DevflowError(f"{name} 多了不在 {made['base_ref']} 的 commit")
                slots.git(p, "branch", "-D", name)
            done.append(f"branch {name}")
        for f in made["folders"]:
            if not f.exists():
                continue
            if why := guard(p, f):
                raise DevflowError(f"不能刪 {f}：{why}")
            shutil.rmtree(f)
            done.append(f"暫存 {f}")
    except (DevflowError, OSError) as e:
        return done, str(e)
    return done, ""


def memory_lines(p, body: str) -> list[str]:
    lines = re.sub(r"<!--.*?-->", "", body or "", flags=re.S).splitlines()
    i = next((i for i, l in enumerate(lines) if review.memory(p).match(l)), None)
    if i is None:
        return []
    m = review.memory(p).match(lines[i])
    return [t.strip() for t in [m[2], *review._follow(lines, i, len(m[1]))] if t.strip()]


def cmd_close(args) -> int:
    p = args.p()
    if args.no_evidence_needed is not None and not args.no_evidence_needed.strip():
        raise DevflowError("--no-evidence-needed 要寫理由", USAGE)
    with coordinator.critical(p, args, f"結案 #{args.issue}") as (logs, me):
        made = plan(p, args, logs)
        pr = made["pr"]
        done, error = _remove(p, made) if args.apply else ([], "")
        if args.apply:
            write_json(logs / "closed" / f"{args.issue}.json", {
                "issue": args.issue, "pr": pr["number"], "merge_commit": made["merge"], "removed": done, "error": error,
                "evidence_refs": made["refs"], "evidence_waived": args.no_evidence_needed or "", "at": iso(args.now), "by": me})
    if error:
        print("已刪：" + ("、".join(done) or "無"))
        raise DevflowError(f"做到一半失敗：{error}；修好後用同一個命令加 --pr {pr['number']} 續跑", PARTIAL)
    if args.apply:
        print("已刪：" + ("、".join(done) or "無"))
    else:
        items = [made["tree"].path] if made["tree"] else []
        print("可以結案；會刪：" + ("、".join([*items, *made["branches"], *map(str, made["folders"])]) or "無") + "。確認後加 --apply")
    for name in made["kept"]:
        print(f"留下 branch {name}：worktree 在用或有沒進 {made['base_ref']} 的 commit")
    for c in made["promises"]:
        print("未兌現的承諾：" + commitments.line(p, c))
    remind(made["remind"])
    remind([f"AC-{n} 沒勾，但沒照「- [ ] AC-{n}」的寫法，程式沒有核對承諾" for n in made["unread"]])
    print("接著由統籌做：")
    for prefix in p["environment"]["test_project_prefixes"]:
        print(f"- 有用到容器時：docker compose -p {prefix}{args.issue} down --volumes --rmi all")
    if p["project_number"]:
        print(f"- 看板設「{p.text('board_done')}」，並讀回")
    for text in memory_lines(p, pr.get("body") or ""):
        if text not in ("無", "無。"):
            print(f"- 記憶：{text}")
    print("- 對照這次的 review、CI 失敗與使用者糾正：每一件跑 lesson record")
    return OK


def register(sub) -> None:
    c = sub.add_parser("close", help="結案檢查；--apply 清理本機 worktree、branch、暫存")
    c.add_argument("issue", type=int)
    c.add_argument("--slug")
    c.add_argument("--pr", type=int)
    c.add_argument("--extra-dir", action="append", default=[], help="PR 本文寫的 worktree 外暫存目錄，可重複")
    c.add_argument("--no-evidence-needed", metavar="理由")
    c.add_argument("--apply", action="store_true")
    c.add_argument("--session")
    c.set_defaults(run=cmd_close)
