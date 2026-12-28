"""所有位置都在這裡解析；其他模組不自己拼專案、資料或安裝位置。

專案根目錄：--project → $DEVFLOW_PROJECT → 從目前目錄往上找，第一個有
  .devflow/workflow.json 或 .git 的目錄。
Skill 根目錄：這個檔解析連結後的位置往上推，所以搬走或以 symlink 安裝都成立。
資料目錄：$DEVFLOW_DATA_DIR → workflow.local.json 的 paths.data_dir → workflow.json 的
  paths.data_dir → <家目錄>/<data_dir_name>。放在 repo 外，各 worktree 共用。
工具：$DEVFLOW_TOOL_<名稱> → workflow.local.json 的 tools.<名稱> → PATH。

進 Git 的 workflow.json 不收絕對路徑；只屬於這台機器的位置寫環境變數或
workflow.local.json（不進 Git）。相對路徑從管理 checkout 算（只有
research_index 與 templates_dir 在各 worktree 裡），不從目前目錄算，所以每個 worktree 用同一份資料。
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path, PurePosixPath, PureWindowsPath

from .util import SETUP, USAGE, DevflowError, run

CONFIG_DIR = ".devflow"
CONFIG = "workflow.json"
LOCAL = "workflow.local.json"
SKILL_NAME = "dev-workflow"

_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def skill_root() -> Path:
    root = Path(__file__).resolve().parents[2]
    if not (root / "SKILL.md").is_file():
        raise DevflowError(f"Skill 安裝不完整，{root} 沒有 SKILL.md；請重新安裝", SETUP)
    return root


def home(environ=None) -> Path:
    env = os.environ if environ is None else environ
    raw = env.get("HOME") or env.get("USERPROFILE")
    if raw:
        return Path(raw)
    try:
        return Path.home()
    except RuntimeError:
        raise DevflowError("找不到家目錄；請設 DEVFLOW_DATA_DIR", SETUP) from None


def is_absolute(text: str) -> bool:
    """任一平台的絕對路徑，或 ~ 開頭（同樣綁定某台機器的位置）。"""
    return (
        PurePosixPath(text).is_absolute()
        or PureWindowsPath(text).is_absolute()
        or bool(PureWindowsPath(text).drive)
        or text.startswith("~")
    )


def expand(text: str, base: Path, environ=None) -> Path:
    """展開 ${VAR} 與 ~；相對路徑接在 base 後面。沒設的變數是錯誤，不當成空字串。"""
    env = os.environ if environ is None else environ

    def value(m: re.Match) -> str:
        if not env.get(m[1]):
            raise DevflowError(f"路徑 {text} 用到的環境變數 {m[1]} 沒有設", SETUP)
        return env[m[1]]

    out = _VAR.sub(value, text)
    if out == "~" or out.startswith(("~/", "~\\")):
        out = str(home(env)) + out[1:]
    path = Path(out)
    return Path(os.path.normpath(path if path.is_absolute() else base / path))


def find_project(explicit: str | None = None, cwd: Path | None = None, environ=None) -> Path:
    env = os.environ if environ is None else environ
    cwd = Path(cwd or os.getcwd())
    for source, raw in (("--project", explicit), ("DEVFLOW_PROJECT", env.get("DEVFLOW_PROJECT"))):
        if raw:
            root = expand(raw, cwd, env)
            if not root.is_dir():
                raise DevflowError(f"{source} 指的專案目錄不存在：{root}", SETUP)
            return root.resolve()
    here = cwd.resolve()
    for folder in (here, *here.parents):
        if (folder / CONFIG_DIR / CONFIG).is_file() or (folder / ".git").exists():
            return folder
    raise DevflowError(
        f"從 {here} 往上找不到專案（沒有 {CONFIG_DIR}/{CONFIG} 也沒有 .git）；"
        "用 --project 或 DEVFLOW_PROJECT 指定",
        SETUP,
    )


_TOOL = re.compile(r"[a-z][a-z0-9_-]*")


def find_tool(name: str, project: Path, local_tools: dict | None = None, environ=None) -> str | None:
    """工具的完整路徑，沒有就 None。指定了卻不能執行是錯誤，不默默換成 PATH 上的另一個。"""
    env = os.environ if environ is None else environ
    if not _TOOL.fullmatch(name):
        raise DevflowError(f"工具名稱不對：{name}", USAGE)
    variable = "DEVFLOW_TOOL_" + name.upper().replace("-", "_")
    for source, raw in (
        (variable, env.get(variable)),
        (f"{LOCAL} 的 tools.{name}", (local_tools or {}).get(name)),
    ):
        if not raw:
            continue
        bare = not re.search(r"[/\\~$]", raw)
        found = shutil.which(raw if bare else str(expand(raw, project, env)), path=env.get("PATH"))
        if not found:
            raise DevflowError(f"{source} 指定的 {name} 不能執行：{raw}", SETUP)
        return found
    return shutil.which(name, path=env.get("PATH"))


def need_tool(name: str, project: Path, local_tools: dict | None = None, environ=None) -> str:
    found = find_tool(name, project, local_tools, environ)
    if not found:
        raise DevflowError(
            f"找不到 {name}：裝好並放進 PATH，或設 DEVFLOW_TOOL_{name.upper().replace('-', '_')}", SETUP
        )
    return found


def main_checkout(project: Path, git: str) -> Path:
    """專案所屬的管理 checkout（linked worktree 的主 worktree）；每次現查，不記下來。"""
    done = run([git, "worktree", "list", "--porcelain"], cwd=project)
    if done.returncode or not done.stdout.startswith("worktree "):
        raise DevflowError(f"{project} 不是 Git 專案：{done.stderr.strip()}", SETUP)
    return Path(done.stdout.splitlines()[0][len("worktree "):])


def primary(root: Path) -> Path:
    """root 是 linked worktree 時，回傳管理 checkout；其他情形是 root 自己。只讀檔，不需要 git。"""
    link = root / ".git"
    if not link.is_file():
        return root
    try:
        folder = root / link.read_text(encoding="utf-8").partition("gitdir:")[2].strip()
        common = Path(os.path.normpath(folder / (folder / "commondir").read_text(encoding="utf-8").strip()))
    except (OSError, UnicodeDecodeError):
        return root
    return common.parent if common.name == ".git" and common.is_dir() else root


def install_targets(project: Path | None = None, environ=None) -> dict[str, Path]:
    """各代理的 Skill 目錄。設定目錄有環境變數就用它，沒有才用該代理的慣例位置。"""
    env = os.environ if environ is None else environ
    claude = expand(env.get("CLAUDE_CONFIG_DIR") or "~/.claude", Path.cwd(), env)
    out = {"claude-user": claude / "skills", "codex-user": home(env) / ".agents" / "skills"}
    if project:
        out["claude-project"] = project / ".claude" / "skills"
        out["codex-project"] = project / ".agents" / "skills"
    return out


def codex_home(environ=None) -> Path:
    env = os.environ if environ is None else environ
    return expand(env.get("CODEX_HOME") or "~/.codex", Path.cwd(), env)


def backup_root(environ=None) -> Path:
    """更新前的備份；不在任何代理的 Skill 目錄底下，才不會被當成另一個 Skill。"""
    env = os.environ if environ is None else environ
    return expand(env.get("XDG_STATE_HOME") or "~/.local/state", Path.cwd(), env) / SKILL_NAME / "backups"


def inside_repo(project: Path) -> str:
    """專案在 Git repo 裡的位置，結尾帶 /；專案就是 repo 根目錄時是空字串。"""
    for folder in (project, *project.parents):
        if (folder / ".git").exists():
            inner = project.relative_to(folder).as_posix()
            return "" if inner == "." else inner + "/"
    return ""


def hook_places(provider: str, project: Path | None, environ=None) -> list[tuple[str, Path]]:
    """[(寫進 hook 設定的寫法, 現在是哪裡)]，照先後找。project 是 None 時找使用者目錄。"""
    env = os.environ if environ is None else environ
    targets = install_targets(project, env)
    if project:
        inner = re.sub(r'(["$`\\])', r"\\\1", inside_repo(project))
        shown = "$CLAUDE_PROJECT_DIR/.claude/skills" if provider == "claude" else f"$(git rev-parse --show-toplevel)/{inner}.agents/skills"
        return [(shown, targets[f"{provider}-project"])]
    if provider == "claude":
        return [("${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills", targets["claude-user"])]
    return [("$HOME/.agents/skills", targets["codex-user"]),
            ("${CODEX_HOME:-$HOME/.codex}/skills", codex_home(env) / "skills")]


def overlaps(a: Path, b: Path) -> bool:
    return a == b or a in b.parents or b in a.parents
