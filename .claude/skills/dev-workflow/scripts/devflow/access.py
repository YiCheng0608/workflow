"""寫入權限預檢：流程要寫的位置現在寫不寫得進去，與 Codex 沙箱最少要開放哪些。

只在各位置建一個暫存檔再刪掉，不改設定、不連網，也不替使用者開放任何權限。"""

from __future__ import annotations

import os
import shlex
from pathlib import Path

from . import paths, slots
from .util import OK, SETUP, USAGE, DevflowError, unwritable

NEVER = ["-s", "workspace-write", "-c", "approval_policy=never"]


def git_dirs(p, cwd: Path | None = None) -> list[Path]:
    """共用的 .git；在 linked worktree 裡再加它自己的 gitdir（Codex 分開保護這兩個）。"""
    cwd = cwd or p.root
    found = [Path(os.path.realpath(cwd / slots.git(p, "rev-parse", x, cwd=cwd))) for x in ("--git-common-dir", "--git-dir")]
    return list(dict.fromkeys(found))


def needs(p, role: str = "coordinator", issue: int | None = None) -> list[tuple[Path, str]]:
    """(位置, 用途)，照角色列最少的。"""
    out = [(x, "commit、fetch" + ("、派工與結案" if role == "coordinator" else "")) for x in git_dirs(p)]
    if role == "coordinator":
        out += [(p.data_dir, "統籌狀態、快照、承諾、存證")]
        if p["dispatch"]["backend"] == "git":
            out.append((p.worktree_root, "派工建 worktree、結案刪除"))
    out.append((p.task_root / f"t{issue}" if issue else p.task_root, "任務檔、留言與暫存"))
    return [(Path(os.path.realpath(x)), why) for x, why in out]


def blocked(places) -> list[str]:
    return [f"{x} 寫不進去：{why}" for x in dict.fromkeys(places) if (why := unwritable(x))]


def too_wide(p, folder: Path) -> bool:
    """包住家目錄或專案的位置不該整個開放。"""
    inside = [Path(os.path.realpath(x)) for x in (paths.home(p.env), p.root, p.main)]
    return any(folder == x or folder in x.parents for x in inside)


def cmd_preflight(args) -> int:
    p = args.p()
    if args.issue is not None and args.issue < 1:
        raise DevflowError("--issue 是正整數", USAGE)
    if not p.configured:
        raise DevflowError("專案沒有設定，跑 devflow.py init", SETUP)
    places, bad = needs(p, args.role, args.issue), 0
    for folder, use in places:
        why = unwritable(folder)
        bad += bool(why)
        print(f"{'寫不進去' if why else '可寫'}：{folder}（{use}）" + (f"：{why}" if why else ""))
    if p.env.get("CODEX_SANDBOX_NETWORK_DISABLED"):
        print("沙箱沒有網路：gh 與連到 GitHub 的 git fetch、push 由使用者在自己的終端機跑")
    if p["dispatch"]["provider"] == "codex":
        wide = [x for x, _ in places if too_wide(p, x)]
        add = [w for x, _ in places if x not in wide for w in ("--add-dir", str(x))]
        print("\nCodex 最少要開放的位置，只加在這一次的命令，不寫進設定：")
        print(shlex.join(["codex", "exec", *NEVER, *add]))
        for x in wide:
            print(f"不要開放 {x}：包住了家目錄或專案。" + ("改用 --issue <號> 只列這張單的暫存，或先把 paths.task_dir 設成專用目錄" if x == Path(os.path.realpath(p.task_root)) else "改設成專用目錄"))
        for x, _ in places:
            if x not in wide and not x.is_dir():
                print(f"還沒有的目錄先建：{shlex.join(['mkdir', '-p', str(x)])}")
        print("- 開放 .git 之後，代理也能改 Git 設定與 .git/hooks，之後任何人在沙箱外跑 git 都會用到；由使用者決定。不開放時，要寫 .git 的命令由使用者跑")
        print("- approval_policy=never 讓沙箱外的請求一律失敗。沒加時，codex exec 可能由自動審查放行沙箱外的命令，不會問人")
    return SETUP if bad else OK


def register(sub) -> None:
    c = sub.add_parser("preflight", help="檢查流程要寫的位置寫不寫得進去；Codex 另外列出最少要開放的位置")
    c.add_argument("--role", choices=("coordinator", "engineer"), default="coordinator")
    c.add_argument("--issue", type=int, help="只列這張單的暫存目錄")
    c.set_defaults(run=cmd_preflight)
