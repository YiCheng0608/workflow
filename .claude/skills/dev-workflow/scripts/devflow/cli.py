"""命令列：每個流程模組以 register(sub) 掛上自己的子命令。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, paths
from .config import Project, init
from .install import install
from .util import OK, SETUP, USAGE, DevflowError, parse_now


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(USAGE, f"{self.prog}: {message}\n")


def emit(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def cmd_init(args) -> int:
    for line in init(paths.find_project(args.project), args.profile, args.name):
        print(line)
    return OK


def cmd_install(args) -> int:
    if args.dest:
        folder = paths.expand(args.dest, Path.cwd())
    else:
        project = paths.find_project(args.project) if args.target.endswith("-project") else None
        folder = paths.install_targets(project)[args.target]
    print(install(folder, args.replace))
    return OK


TOOLS = {
    "git": "必要",
    "gh": "讀寫 GitHub 用（本工具只印命令，不呼叫）",
    "orca": "dispatch.backend 是 orca 時派工與結案用",
}


def cmd_doctor(args) -> int:
    """印出每個解析到的位置與工具；缺必要項目時非 0。"""
    p = Project(paths.find_project(args.project))
    problems = []
    tools = {}
    for name, use in TOOLS.items():
        try:
            tools[name] = p.tool(name, required=False)
        except DevflowError as e:
            tools[name] = None
            problems.append(str(e))
            continue
        needed = name == "git" or (name == "orca" and p["dispatch"]["backend"] == "orca")
        if tools[name] is None and needed:
            problems.append(f"找不到 {name}（{use}）")
    if not p.configured:
        problems.append("專案沒有設定，跑 devflow.py init")
    else:
        try:
            p.claim()
        except (DevflowError, OSError) as e:
            problems.append(str(e))
        if not p["github_repo"]:
            problems.append("github_repo 沒有設（owner/name），GitHub 命令與留言連結核對不能用")
    where = {"project": p.root, "config": p.config_path, "skill": paths.skill_root(),
             "data": p.data_dir, "tasks": p.task_root, "release": p.path("release_dir"),
             "research_index": p.path("research_index"), "evidence": p.evidence_dir,
             "templates": p.path("templates_dir") or paths.skill_root() / "assets" / "templates"}
    if tools.get("git"):
        try:
            where["main_checkout"] = paths.main_checkout(p.root, tools["git"])
            where["worktrees"] = p.worktree_root
        except DevflowError as e:
            problems.append(str(e))
    emit({"version": __version__, "python": sys.version.split()[0], "name": p.name,
          "paths": {k: str(v) if v else None for k, v in where.items()},
          "tools": tools, "problems": problems})
    return SETUP if problems else OK


def build() -> Parser:
    parser = Parser(prog="devflow.py", description="需求到發布的開發流程工具：標準庫、離線，不對外寫入。")
    parser.add_argument("--project", help="專案根目錄；預設 $DEVFLOW_PROJECT，再來從目前目錄往上找")
    parser.add_argument("--now", help="以這個 ISO 時間判定（測試與重播用）")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True, parser_class=Parser)

    c = sub.add_parser("init", help="在專案建立 .devflow/workflow.json")
    c.add_argument("--profile", help="以設定範本起頭，例如 stock-lab")
    c.add_argument("--name", help="專案名稱，預設是目錄名")
    c.set_defaults(run=cmd_init)

    c = sub.add_parser("install", help="把這份 Skill 裝到代理的 Skill 目錄")
    where = c.add_mutually_exclusive_group(required=True)
    where.add_argument("--target", choices=("claude-user", "codex-user", "claude-project", "codex-project"))
    where.add_argument("--dest", help="任意 Skill 目錄")
    c.add_argument("--replace", action="store_true", help="更新已安裝的同名 Skill")
    c.set_defaults(run=cmd_install)

    c = sub.add_parser("doctor", help="印出解析到的位置與工具")
    c.set_defaults(run=cmd_doctor)

    from . import FLOW

    for module in FLOW():
        module.register(sub)
    return parser


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build().parse_args(argv)
    try:
        args.now = parse_now(args.now)
        args.p = lambda: Project(paths.find_project(args.project))
        return args.run(args)
    except DevflowError as e:
        print(f"devflow: {e}", file=sys.stderr)
        return e.code
    except BrokenPipeError:
        return OK
