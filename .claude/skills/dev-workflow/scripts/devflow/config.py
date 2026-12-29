"""設定：assets/workflow.default.json 是預設規則，專案的 workflow.json 覆寫，workflow.local.json
只放這台機器的 paths 與 tools。不認得的鍵是錯誤，免得拼錯的鍵默默變回預設。"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import uuid
from pathlib import Path

from . import paths
from .util import REFUSED, SETUP, DevflowError, read_json, run, write_json, zone

OWNER_FILE = "project.json"
_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
_NAME = re.compile(r"[^\s/\\:*?\"<>|\x00-\x1f][^/\\:*?\"<>|\x00-\x1f]*")
_REF = re.compile(r"(?!-)(?!.*\.\.)[A-Za-z0-9._/-]+")


def _defaults() -> dict:
    return read_json(paths.skill_root() / "assets" / "workflow.default.json", "預設設定")


def _merge(base: dict, over: dict, where: str, trail: str = "") -> dict:
    out = copy.deepcopy(base)
    for key, value in over.items():
        if key.startswith("$"):
            continue
        name = f"{trail}{key}"
        if key not in base:
            raise DevflowError(f"{where}：不認得的鍵 {name}", SETUP)
        old = base[key]
        if isinstance(old, dict) and "$free" not in old:
            if not isinstance(value, dict):
                raise DevflowError(f"{where}：{name} 要是物件", SETUP)
            out[key] = _merge(old, value, where, name + ".")
            continue
        if old is not None and value is not None:
            kind = (int, float) if isinstance(old, float) else type(old)
            same = isinstance(value, kind) and isinstance(value, bool) == isinstance(old, bool)
            if not same:
                raise DevflowError(f"{where}：{name} 型別不對，要是 {type(old).__name__}", SETUP)
        elif value is None and old is not None:
            raise DevflowError(f"{where}：{name} 不能是 null", SETUP)
        out[key] = copy.deepcopy(value)
    return out


def _strip(value):
    """拿掉 $ 開頭的註記鍵。"""
    if isinstance(value, dict):
        return {k: _strip(v) for k, v in value.items() if not k.startswith("$")}
    return value


def _bad_window(w) -> bool:
    return not (
        isinstance(w, list) and len(w) == 2 and all(isinstance(t, str) and _TIME.fullmatch(t) for t in w)
        and w[0] < w[1]
    )


def _strings(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value)


def check(data: dict, where: str) -> None:
    def fail(text: str):
        raise DevflowError(f"{where}：{text}", SETUP)

    for key in ("name", "data_dir_name"):
        if data[key] and (not _NAME.fullmatch(data[key]) or data[key] in (".", "..")):
            fail(f"{key} 要是單一名稱，不含路徑分隔字：{data[key]}")
    if not _REF.fullmatch(data["base_branch"]) or not _REF.fullmatch(data["remote"]):
        fail("base_branch 與 remote 要是 Git 名稱")
    for key in ("slots", "snapshot_max_age_minutes"):
        if data[key] < 1:
            fail(f"{key} 要是正整數")
    for key in ("dispatch_quiet_windows", "commitment_avoid_windows"):
        if any(_bad_window(w) for w in data["environment"][key]):
            fail(f'environment.{key} 的每一項要是 ["HH:MM", "HH:MM"]，開始早於結束')
    for w in data["release"]["forbidden_windows"]:
        if _bad_window(w):
            fail('release.forbidden_windows 的每一項要是 ["HH:MM", "HH:MM"]')
    for section, key in (
        ("review", "required_checks"), ("review", "high_risk_paths"), ("review", "product_paths"),
        ("review", "screenshot_paths"), ("review", "diff_exclude"), ("review", "outbound_patterns"), ("review", "trusted_logins"),
        ("release", "deploy_command"), ("release", "rollback_command"), ("release", "backup_command"),
        ("release", "readback_command"), ("release", "schema_command"), ("release", "cleanup_command"),
        ("release", "blocking_jobs"), ("authorization", "actions"), ("text", "prompt_marks"),
        ("text", "echo_reports"), ("text", "issue_sections"), ("text", "issue_fields"), ("text", "task_sections"),
        ("text", "dependency_words"), ("text", "wait_patterns"), ("text", "wait_next_patterns"), ("text", "strict_wait_patterns"),
        ("text", "strict_wait_next_patterns"), ("text", "wait_after_words"), ("environment", "weekday_only_words"), ("environment", "test_project_prefixes"),
        ("research", "inputs"), ("research", "strong_words"),
    ):
        if not _strings(data[section][key]):
            fail(f"{section}.{key} 要是字串陣列")
    if not data["review"]["required_checks"]:
        fail("review.required_checks 不能是空的：沒有必要檢查就沒有 CI 證據")
    for pattern in data["review"]["outbound_patterns"]:
        try:
            re.compile(pattern)
        except re.error as e:
            fail(f"review.outbound_patterns 的 {pattern} 不是有效的樣式（{e}）")
    for key in ("wait_patterns", "wait_next_patterns", "strict_wait_patterns", "strict_wait_next_patterns"):
        for pattern in data["text"][key]:
            try:
                re.compile(pattern)
            except re.error as e:
                fail(f"text.{key} 的 {pattern} 不是有效的樣式（{e}）")
    if data["dispatch"]["provider"] not in data["agents"]:
        fail(f"dispatch.provider 沒有列在 agents：{data['dispatch']['provider']}")
    if any(not v.strip() for k, v in data["text"].items() if isinstance(v, str)):
        fail("text 的每個值都不能是空的")
    if data["dispatch"]["backend"] not in ("orca", "git"):
        fail("dispatch.backend 只收 orca 或 git")
    if not data["coordinator_mark"].startswith("<!--") or "\n" in data["coordinator_mark"]:
        fail("coordinator_mark 要是單行 HTML 註解")
    for name, spec in data["environment"]["exclusive_resources"].items():
        if name != "$free" and not (isinstance(spec, dict) and isinstance(spec.get("label"), str)
                                    and _strings(spec.get("conflicts", []))):
            fail(f'environment.exclusive_resources.{name} 要是 {{"label": "…", "conflicts": […]}}')
    for key, value in data["paths"].items():
        if value is not None and paths.is_absolute(value):
            fail(
                f"paths.{key} 不能寫絕對路徑或 ~：{value}。相對專案根目錄寫，或用 ${{環境變數}}；"
                f"只屬於這台機器的寫進 {paths.LOCAL}"
            )


class Project:
    """一個專案的設定與位置；路徑都在這裡取得。"""

    def __init__(self, root: Path, environ=None):
        self.env = os.environ if environ is None else environ
        self.root = root
        self.main = paths.primary(root)
        self.config_path = root / paths.CONFIG_DIR / paths.CONFIG
        defaults = _defaults()
        self.configured = self.config_path.is_file()
        shared = read_json(self.config_path, "專案設定") if self.configured else {}
        if not isinstance(shared, dict):
            raise DevflowError(f"{self.config_path}：最外層要是物件", SETUP)
        data = _merge(defaults, shared, str(self.config_path))
        check(data, str(self.config_path))
        self.local = self._local()
        self.data = _strip(data)
        self.name = data["name"] or root.name
        self.tz = zone(data["timezone"])

    def _local(self) -> dict:
        path = self.root / paths.CONFIG_DIR / paths.LOCAL
        if not path.is_file():  # 不進 Git，所以只在管理 checkout 有
            path = self.main / paths.CONFIG_DIR / paths.LOCAL
        if not path.is_file():
            return {"paths": {}, "tools": {}}
        raw = read_json(path, "本機設定")
        if not isinstance(raw, dict) or set(raw) - {"paths", "tools"}:
            raise DevflowError(f"{path}：只收 paths 與 tools", SETUP)
        known = _defaults()["paths"]
        out = {"paths": raw.get("paths", {}), "tools": raw.get("tools", {})}
        for key, value in (*out["paths"].items(), *out["tools"].items()):
            if not isinstance(value, str) or not value:
                raise DevflowError(f"{path}：{key} 要是非空字串", SETUP)
        if unknown := set(out["paths"]) - set(known):
            raise DevflowError(f"{path}：不認得的 paths.{'、'.join(sorted(unknown))}", SETUP)
        return out

    def __getitem__(self, key: str):
        return self.data[key]

    def path(self, key: str) -> Path | None:
        """paths.<key>：環境變數、本機設定、專案設定；都沒有是 None。"""
        raw = (
            self.env.get("DEVFLOW_" + key.upper())
            or self.local["paths"].get(key)
            or self.data["paths"][key]
        )
        base = self.root if key in ("research_index", "templates_dir") else self.main
        return paths.expand(raw, base, self.env) if raw else None

    @property
    def data_dir(self) -> Path:
        found = self.path("data_dir")
        return found or paths.home(self.env) / (self.data["data_dir_name"] or f"{self.name}-data")

    @property
    def logs(self) -> Path:
        return self.data_dir / "logs"

    @property
    def task_root(self) -> Path:
        """worktree 外的任務暫存 <task_root>/t<issue>。"""
        return self.path("task_dir") or paths.home(self.env)

    @property
    def evidence_dir(self) -> Path:
        return self.path("evidence_dir") or self.data_dir / "evidence"

    @property
    def base_ref(self) -> str:
        return f"{self.data['remote']}/{self.data['base_branch']}"

    def text(self, key: str):
        return self.data["text"][key]

    @property
    def worktree_root(self) -> Path:
        """git backend 建 worktree 的位置；預設是管理 checkout 旁邊的 <目錄名>-worktrees。"""
        found = self.path("worktree_dir")
        if found:
            return found
        main = paths.main_checkout(self.root, self.tool("git"))
        return main.parent / f"{main.name}-worktrees"

    def tool(self, name: str, required: bool = True) -> str | None:
        find = paths.need_tool if required else paths.find_tool
        return find(name, self.main, self.local["tools"], self.env)

    def claim(self) -> Path:
        """寫狀態之前呼叫：資料目錄屬於這個專案才回傳 logs。兩個同名專案不會共用佇列與承諾。"""
        if not self.configured:
            raise DevflowError(f"{self.root} 還沒有設定，先跑 devflow.py init", SETUP)
        data = self.data_dir
        if any(paths.overlaps(Path(os.path.realpath(data)), x.resolve()) for x in (self.root, self.main)):
            raise DevflowError(f"資料目錄不能在專案裡面或包住專案：{data}", SETUP)
        mine = self.data["project_id"]
        if not mine:
            raise DevflowError(f"{self.config_path} 沒有 project_id，跑 devflow.py init 補上", SETUP)
        owner = data / OWNER_FILE
        if owner.is_file():
            theirs = read_json(owner, "資料目錄的歸屬檔")
            if not isinstance(theirs, dict) or theirs.get("project_id") != mine:
                raise DevflowError(
                    f"資料目錄 {data} 屬於另一個專案（{owner}）；改 data_dir_name 或 DEVFLOW_DATA_DIR",
                    REFUSED,
                )
        else:
            write_json(owner, {"project_id": mine, "name": self.name})
        self.logs.mkdir(parents=True, exist_ok=True)
        return self.logs

    def digest(self) -> str:
        """影響判定的設定內容，寫進證據讓換了設定的舊證據看得出來。"""
        return hashlib.sha256(json.dumps(self.data, sort_keys=True).encode()).hexdigest()[:12]


def gates(root: Path) -> list[str]:
    """會放寬關卡的檔，改到就要獨立審查。路徑從 Git repo 根目錄寫，和 git diff 一樣。"""
    inner = paths.inside_repo(root)
    out = [".github/workflows/", *(inner + x for x in (f"{paths.CONFIG_DIR}/{paths.CONFIG}", ".claude/settings.json", ".codex/hooks.json"))]
    for folder in (".claude/skills", ".agents/skills"):
        if (root / folder / paths.SKILL_NAME).is_dir() and not (root / folder).is_symlink():
            out += [f"{inner}{folder}/{paths.SKILL_NAME}/{x}/" for x in ("scripts", "assets")]
    return out


def tracked(root: Path, git: str) -> list[str]:
    done = run([git, "ls-files", "-z", "--full-name"], cwd=root)
    return [x for x in done.stdout.split("\0") if x] if not done.returncode else []


def remote_facts(root: Path, git: str, remote: str | None = None) -> dict[str, str]:
    """本機 Git 已知的 remote、github_repo、base_branch；看不出來的不放。不連網。"""
    def ask(*args: str) -> str:
        done = run([git, *args], cwd=root)
        return done.stdout.strip() if not done.returncode else ""
    names = ask("remote").split()
    remote = remote or ("origin" if "origin" in names or len(names) != 1 else names[0])
    if remote not in names:
        return {}
    out = {"remote": remote}
    if m := re.search(r"(?:^|[@/.])github\.com(?::\d+)?[:/]+([^/\s]+/[^/\s]+?)(?:\.git)?/?$", ask("remote", "get-url", remote)):
        out["github_repo"] = m[1]
    head = ask("symbolic-ref", "--quiet", "--short", f"refs/remotes/{remote}/HEAD").partition("/")[2]
    there = [x for x in ask("for-each-ref", "--format=%(refname:lstrip=3)", f"refs/remotes/{remote}").splitlines() if x != "HEAD"]
    known = [x for x in there if x in ("main", "master")] or there
    if head or len(known) == 1:
        out["base_branch"] = head or known[0]
    return out


def init(root: Path, profile: str | None, name: str | None, given: dict | None = None) -> list[str]:
    """建 .devflow/workflow.json；已有的不覆寫，只補 project_id。"""
    path = root / paths.CONFIG_DIR / paths.CONFIG
    done = []
    given = {k: v for k, v in (given or {}).items() if v}
    if path.is_file():
        data = read_json(path, "專案設定")
        if not data.get("project_id"):
            data["project_id"] = str(uuid.uuid4())
            write_json(path, data)
            done.append(f"補上 project_id：{path}")
        else:
            done.append(f"已有設定，未改：{path}")
        if given:
            done.append("這次給的選項沒有寫入；要改就直接編輯設定檔")
    else:
        git = paths.find_tool("git", root)
        facts = remote_facts(root, git) if git else {}
        facts.update({k: given[k] for k in ("github_repo", "base_branch") if k in given})
        data = {}
        if profile:
            source = paths.skill_root() / "assets" / "profiles" / f"{profile}.json"
            if not source.is_file():
                names = "、".join(p.stem for p in sorted(source.parent.glob("*.json")))
                raise DevflowError(f"沒有設定範本 {profile}；有：{names}", SETUP)
            data = read_json(source, "設定範本")
            if facts.get("github_repo") != data.get("github_repo"):  # 別的專案只借規則，不借身分
                for key in ("name", "data_dir_name", "github_repo", "project_number", "governance_issue", "coordinator_mark"):
                    data.pop(key, None)
                data.get("research", {}).pop("list_issue", None)
        data = {"governance_issue": 0, **data, **facts, "name": name or data.get("name") or root.name, "project_id": str(uuid.uuid4())}
        backend = given.get("backend") or ("orca" if paths.find_tool("orca", root) else "git")
        data["dispatch"] = {**data.get("dispatch", {}), "backend": backend, "provider": given.get("provider") or "claude"}
        review = data.setdefault("review", {})
        if not profile:
            review["high_risk_paths"] = gates(root)
        for key, option in (("product_paths", "product"), ("high_risk_paths", "high_risk")):
            if option in given:
                review[key] = list(dict.fromkeys([*review.get(key, []), *given[option]]))
        check(_merge(_defaults(), data, str(path)), str(path))
        write_json(path, data)
        done.append(f"建立 {path}")
        done.append(f"github_repo：{data.get('github_repo') or '看不出來，要自己填'}；主線：{data.get('base_branch') or '看不出來，先用預設的 master'}；派工：{data['dispatch']['provider']}、{backend}")
        if not review.get("product_paths"):
            done.append("還沒設 review.product_paths：設好之前，高風險以外的改動都當成產品，要 Issue")
        if "high_risk" not in given and not profile:
            done.append("review.high_risk_paths 只列了 CI、設定與 hook；專案的遷移、部署、排程、金流、權限要自己加")
    ignore = path.parent / ".gitignore"
    if not ignore.exists():
        ignore.write_text(paths.LOCAL + "\n", encoding="utf-8")
        done.append(f"建立 {ignore}（{paths.LOCAL} 不進 Git）")
    return done
