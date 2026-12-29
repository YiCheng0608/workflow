"""命令列：每個流程模組以 register(sub) 掛上自己的子命令。"""

from __future__ import annotations

import argparse
import errno
import shlex
import sys
from pathlib import Path

from . import __version__, paths
from .config import Project, init
from .install import check, install, old_links, places
from .util import OK, SETUP, USAGE, DevflowError, parse_now


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(USAGE, f"{self.prog}: {message}\n")


def cmd_init(args) -> int:
    for line in init(paths.find_project(args.project), args.profile, args.name, {
            "github_repo": args.github_repo, "base_branch": args.base_branch, "provider": args.provider,
            "backend": args.backend, "product": args.product, "high_risk": args.high_risk}):
        print(line)
    print("接著跑 devflow.py doctor")
    return OK


def cmd_install(args) -> int:
    if args.check:
        try:
            project = paths.find_project(args.project)
        except DevflowError:
            if args.project:
                raise
            project = None
        print("\n".join(check(project)))
        return OK
    project = None
    if args.dest:
        folder = paths.expand(args.dest, Path.cwd())
    else:
        project = paths.find_project(args.project) if args.target.endswith("-project") else None
        folder = paths.install_targets(project)[args.target]
    target, notes = install(folder, args.replace)
    print(target)  # stdout 只有位置，說明走 stderr
    if links := old_links(list(places(project).values())):
        notes.append(f"另有 {len(links)} 個舊 Skill 的連結沒有動，用 install --check 看")
    script = shlex.quote(str(target / "scripts" / "devflow.py"))
    notes.append(f"第一次用：在專案裡跑 python3 {script} init")
    print("\n".join(notes), file=sys.stderr)
    return OK


def build() -> Parser:
    parser = Parser(prog="devflow.py", description="需求到發布的開發流程工具：只用標準庫，不對外寫入。只有 snapshot fetch 與 events run 會連網（用 gh 唯讀查詢），其他命令都離線。")
    parser.add_argument("--project", help="專案根目錄；預設 $DEVFLOW_PROJECT，再來從目前目錄往上找")
    parser.add_argument("--now", help="以這個 ISO 時間判定（測試與重播用）")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True, parser_class=Parser)

    c = sub.add_parser("init", help="在專案建立 .devflow/workflow.json")
    c.add_argument("--profile", help="以設定範本起頭，例如 stock-lab")
    c.add_argument("--name", help="專案名稱，預設是目錄名")
    c.add_argument("--github-repo", metavar="OWNER/NAME", help="預設從 Git 遠端的網址讀")
    c.add_argument("--base-branch", help="主線；預設讀遠端的 HEAD")
    c.add_argument("--provider", help="派工用的代理：claude（預設）或 codex")
    c.add_argument("--backend", choices=("orca", "git"), help="預設看這台機器有沒有 orca")
    c.add_argument("--product", action="append", metavar="PATH", help="產品程式的路徑，目錄以 / 結尾；可重複")
    c.add_argument("--high-risk", action="append", metavar="PATH", help="要獨立審查的路徑（遷移、部署、排程等）；可重複")
    c.set_defaults(run=cmd_init)

    c = sub.add_parser("install", help="把這份 Skill 裝到代理的 Skill 目錄")
    where = c.add_mutually_exclusive_group(required=True)
    where.add_argument("--target", choices=("claude-user", "codex-user", "claude-project", "codex-project"))
    where.add_argument("--dest", help="任意 Skill 目錄")
    where.add_argument("--check", action="store_true", help="只列出裝在哪裡、版本與舊連結，不改任何檔")
    c.add_argument("--replace", action="store_true", help="更新已安裝的 dev-workflow；先備份再換")
    c.add_argument("--project", default=argparse.SUPPRESS, help="裝到哪個專案；預設從目前目錄往上找")
    c.set_defaults(run=cmd_install)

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
    except OSError as e:
        if e.errno not in (errno.EACCES, errno.EPERM, errno.EROFS):
            raise
        print(f"devflow: 沒有權限存取 {e.filename or '檔案'}（{e.strerror}）。在代理的沙箱裡時跑 devflow.py preflight 看要開放哪些位置；"
              "資料目錄可用 DEVFLOW_DATA_DIR 或 .devflow/workflow.local.json 的 paths.data_dir 換到寫得進去的地方", file=sys.stderr)
        return SETUP
