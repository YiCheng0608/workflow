"""接進專案時用的：doctor 檢查設定，hook-config 與 ci-config 印出要放進專案的內容。"""

from __future__ import annotations

import copy
import json
import os
import re
import shlex
import shutil
import sys
from pathlib import Path

from . import __version__, access, config, install, intake, paths
from .util import OK, REFUSED, SETUP, DevflowError, read_json, read_text, write_atomic, write_json

TOOLS = {
    "git": "必要",
    "gh": "讀寫 GitHub 用（本工具只印命令，不呼叫）",
    "orca": "dispatch.backend 是 orca 時派工與結案用",
}
OUR_HOOK = re.compile(rf"{paths.SKILL_NAME}/scripts/devflow\.py\\?\"?\s+hook\b")


def _top(project: Path) -> Path:
    """專案所在的 Git repo 根目錄。"""
    for _ in Path(paths.inside_repo(project)).parts:
        project = project.parent
    return project


# --- 審查路徑

def _paths_report(p, files: list[str]) -> tuple[list[str], list[str], dict[str, int]]:
    """(問題, 提醒, 會當成文件的頂層位置與檔數)"""
    r, problems, warnings = p["review"], [], []
    inner = paths.inside_repo(p.root)
    if not r["product_paths"]:
        tops = sorted({inner + x[len(inner):].split("/")[0] + "/" for x in files if "/" in x[len(inner):] and x[len(inner)] != "."})
        problems.append("review.product_paths 沒設：列出產品程式的位置" + (f"（目前的目錄有 {'、'.join(tops[:12])}）" if tops else "")
                        + '；真的沒有產品程式就寫 ["!*"]。設好之前，高風險以外的改動都當成產品')
    if not r["high_risk_paths"]:
        problems.append('review.high_risk_paths 沒設：改遷移、部署、CI、設定都不會要求獨立審查；至少列 '
                        + "、".join(config.gates(p.root)) + '；真的沒有就寫 ["!*"]')
    else:
        gates = config.gates(p.root)
        open_ = [g for g in gates if any(x == g or g.endswith("/") and x.startswith(g) for x in files)
                 and not intake.matches(g + "x" if g.endswith("/") else g, r["high_risk_paths"])]
        if open_:
            warnings.append(f"改了會放寬關卡、卻不在 review.high_risk_paths：{'、'.join(open_)}")
        for key in ("product_paths", "high_risk_paths"):
            idle = [x for x in r[key] if x[0] != "!" and x not in gates and not any(intake.matches(f, [x]) for f in files)]
            if idle and files:
                warnings.append(f"review.{key} 對不到任何已追蹤的檔：{'、'.join(idle)}（目錄要以 / 結尾，從 Git repo 根目錄寫）")
    plain: dict[str, int] = {}
    for x in files:
        if r["product_paths"] and intake.triage(p, [x])[0] == 3:
            first, slash, _ = x[len(inner):].partition("/")
            plain[inner + first + slash] = plain.get(inner + first + slash, 0) + 1
    return problems, warnings, plain


# --- CI

def _lines(text: str):
    """(縮排, 內容)；去掉註解與空行。"""
    for line in text.splitlines():
        bare = re.sub(r"(?:^|\s)#.*", "", line).rstrip()
        if bare:
            yield len(bare) - len(bare.lstrip()), bare.strip()


def _key(text: str) -> tuple[str, str]:
    key, _, value = text.partition(":")
    return key.strip().strip("'\""), value.strip()


def _jobs(text: str) -> list[tuple[str, bool]]:
    """[(檢查名稱, 後面會不會接別的字)]；只認常見的區塊寫法，不是完整的 YAML 解析。
    會接別的字的只有 job 自己的 uses（可重用的 workflow）與 strategy.matrix；step 裡的同名欄位不算。"""
    out, inside, level, field, parent = [], False, 0, 0, ""
    for indent, bare in _lines(text):
        key, value = _key(bare)
        if not indent:
            inside, level = key == "jobs", 0
            continue
        if not inside:
            continue
        level = level or indent
        if indent == level:
            field, parent = 0, ""
            out.append([key, False])
            continue
        field = field or indent
        if indent == field:
            parent = key
            if key == "name":
                out[-1][0] = value.strip("'\"")
            elif key == "uses" or key == "strategy" and "matrix" in value:
                out[-1][1] = True
        elif parent == "strategy" and key == "matrix":
            out[-1][1] = True
    return [(name, more) for name, more in out]


def _events(text: str) -> set[str]:
    """workflow 的 on 列了哪些事件；分支等條件不算。"""
    out, inside, level = set(), False, 0
    for indent, bare in _lines(text):
        key, value = _key(bare)
        if not indent and not (inside and bare.startswith("- ")):
            inside, level = key == "on", 0
            if inside:
                out |= set(re.findall(r"\w+", value))
            continue
        if inside:
            level = level or indent
            if indent == level:
                out.add(key[2:].strip() if key.startswith("- ") else key)
    return out


def _ci_report(p) -> list[str]:
    folder = _top(p.root) / ".github" / "workflows"
    files = {f: read_text(f, "CI 設定") for f in sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")])}
    checks, base = p["review"]["required_checks"], p["review"]["base_ci_workflow"]
    if not files:
        return [f"沒有 .github/workflows：PR 沒有 {'、'.join(checks)} 這些檢查，merge-check 會一直拒絕"]
    out, jobs = [], [j for t in files.values() for j in _jobs(t)]
    if not any("${{" in name for name, _ in jobs):
        gone = [c for c in checks if not any(c == name and not more or more and c.startswith((name + " (", name + " / ")) for name, more in jobs)]
        if gone:
            out.append(f"review.required_checks 的 {'、'.join(gone)} 在 .github/workflows 找不到同名的 job（有 {'、'.join(n for n, _ in jobs)}）；對不上時 merge-check 會一直拒絕。由其他 CI 提供的不用管")
    named = {(m[1].strip().strip("'\"") if (m := re.search(r"^name:\s*(.+?)\s*(?: #.*)?$", t, re.M)) else f.name): t for f, t in files.items()}
    if base not in named:
        out.append(f"review.base_ci_workflow 的「{base}」不是任何 workflow 的名稱（有 {'、'.join(named)}）；主線 CI 會查不到")
    elif "push" not in _events(named[base]):
        out.append(f"workflow「{base}」沒有在 push 時跑，主線不會有 CI 結果")
    return out


# --- hook

def _hook_files(provider: str, project: Path) -> tuple[list[Path], Path]:
    """([專案的設定檔], 使用者的設定檔)"""
    if provider == "claude":
        return [project / ".claude" / "settings.json", project / ".claude" / "settings.local.json"], paths.install_targets()["claude-user"].parent / "settings.json"
    return [project / ".codex" / "hooks.json"], paths.codex_home() / "hooks.json"


def _hook_commands(file: Path) -> list[str]:
    """設定檔裡屬於這個 Skill 的 hook 命令。"""
    if not file.is_file() or not OUR_HOOK.search(read_text(file, "hook 設定")):
        return []
    found = []

    def walk(value) -> None:
        if isinstance(value, dict):
            if isinstance(value.get("command"), str) and OUR_HOOK.search(value["command"]):
                found.append(value["command"])
            value = list(value.values())
        if isinstance(value, list):
            for x in value:
                walk(x)
    walk(read_json(file, "hook 設定"))
    return found


def _hook_report(p) -> tuple[list[str], list[str], list[Path]]:
    """(問題, 提醒, 有我們 hook 的專案設定檔)"""
    problems, warnings, shared, active = [], [], [], set()
    for provider in ("claude", "codex"):
        mine, user = _hook_files(provider, p.root)
        places = paths.hook_places(provider, p.root) + paths.hook_places(provider, None)
        for f in (*mine, user):
            try:
                commands = _hook_commands(f)
            except DevflowError as e:
                warnings.append(f"看不出 hook 指到哪裡：{e}")
                commands = ["?"]
            if not commands:
                continue
            active.add(provider)
            if f != user:
                shared.append(f)
            for shown, folder in places:
                place = folder / paths.SKILL_NAME
                if any(f'"{shown}/' in c for c in commands) and not (place / "scripts" / "devflow.py").is_file():
                    problems.append(f"{f} 的 hook 指到 {place}，但那裡沒有 Skill：代理的每個工具都會被擋。裝回去，或從設定檔拿掉這個 hook")
    provider = p["dispatch"]["provider"]
    if provider in ("claude", "codex") and provider not in active:
        warnings.append(f"沒有 hook：強推、直推主線、讀 .env 這些只剩文件規定。跑 devflow.py hook-config --provider {provider} --scope <project 或 user> --write")
    if "codex" in active:
        warnings.append("Codex 的 hook 要由使用者在互動畫面用 /hooks 核可才會執行，只信任目錄不夠，而且 codex exec 不一定提示；這裡看不出核可了沒，請代理執行 cat .env.hook-check 確認")
    if provider == "codex":
        warnings.append("Codex 預設沙箱寫不進 .git 與家目錄，也沒有網路；codex exec 又可能由自動審查放行沙箱外的命令。跑 devflow.py preflight 看最少要開放的位置與參數")
    return problems, warnings, shared


def cmd_doctor(args) -> int:
    """印出每個解析到的位置與工具；缺必要項目時非 0。"""
    p = config.Project(paths.find_project(args.project))
    problems, warnings, plain = [], [], {}
    tools = {}
    for name, use in TOOLS.items():
        try:
            tools[name] = p.tool(name, required=False)
        except DevflowError as e:
            tools[name] = None
            problems.append(str(e))
            continue
        needed = name == "git" or (name == "orca" and p["dispatch"]["backend"] == "orca")
        if tools[name] is None:
            (problems if needed else warnings if name == "gh" else []).append(f"找不到 {name}（{use}）")
    if not p.configured:
        problems.append("專案沒有設定，跑 devflow.py init")
    else:
        try:
            p.claim()
        except DevflowError as e:
            problems.append(str(e))
        except OSError as e:
            problems.append(f"資料目錄 {p.data_dir} 寫不進去（{e.strerror}）；用 DEVFLOW_DATA_DIR 或 workflow.local.json 的 paths.data_dir 換位置")
        if not p["github_repo"]:
            problems.append("github_repo 沒有設（owner/name），GitHub 命令與留言連結核對不能用")
    where = {"project": p.root, "config": p.config_path, "skill": paths.skill_root(),
             "data": p.data_dir, "tasks": p.task_root, "release": p.path("release_dir"),
             "research_index": p.path("research_index"), "evidence": p.evidence_dir,
             "templates": p.path("templates_dir") or paths.skill_root() / "assets" / "templates"}
    if git := tools.get("git"):
        try:
            where["main_checkout"] = paths.main_checkout(p.root, git)
            where["worktrees"] = p.worktree_root
        except DevflowError as e:
            problems.append(str(e))
        else:
            if p.configured:
                more, soft, plain = _project_report(p, git)
                problems += more
                warnings += soft
                if stuck := access.blocked(x for x, _ in access.needs(p) if x != Path(os.path.realpath(p.data_dir))):
                    problems.append("；".join(stuck) + "。跑 devflow.py preflight 看用途與要開放的位置")
    print(json.dumps({"version": __version__, "python": sys.version.split()[0], "name": p.name,
                      "github_repo": p["github_repo"], "base": p.base_ref,
                      "paths": {k: str(v) if v else None for k, v in where.items()},
                      "tools": tools, "treated_as_docs": plain, "warnings": warnings, "problems": problems}, ensure_ascii=False, indent=2))
    return SETUP if problems else OK


def _project_report(p, git: str) -> tuple[list[str], list[str], dict[str, int]]:
    files = config.tracked(p.root, git)
    problems, warnings, plain = _paths_report(p, files)
    facts = config.remote_facts(p.root, git, p["remote"])
    if not facts:
        problems.append(f"Git 沒有叫 {p['remote']} 的遠端")
    elif config.run([git, "rev-parse", "--verify", "--quiet", f"refs/remotes/{p.base_ref}"], cwd=p.root).returncode:
        hint = f"；遠端的主線看來是 {facts['base_branch']}" if facts.get("base_branch") else ""
        problems.append(f"本機沒有 {p.base_ref}{hint}：先 git fetch {p['remote']}，還是沒有就改 base_branch")
    if p["github_repo"] and facts.get("github_repo", p["github_repo"]).lower() != p["github_repo"].lower():
        warnings.append(f"github_repo 是 {p['github_repo']}，但 {p['remote']} 指到 {facts['github_repo']}；不是刻意用 fork 就改掉")
    warnings += _ci_report(p)
    more, soft, hooks = _hook_report(p)
    skills = [p.root / x / paths.SKILL_NAME / "SKILL.md" for x in (".claude/skills", ".agents/skills")]
    needed = [p.config_path, *(f for f in hooks if f.name != "settings.local.json"), *(f for f in skills if f.is_file())]
    top = os.path.realpath(_top(p.root))
    absent = [x for f in needed if (x := Path(os.path.relpath(os.path.realpath(f), top)).as_posix()) not in files]
    if absent:
        warnings.append(f"還沒進 Git，派工另開的 worktree 裡不會有：{'、'.join(dict.fromkeys(absent))}")
    return problems + more, warnings + soft, plain


# --- 印出要放進專案的內容

def _hooks(provider: str, scope: str, project: Path | None) -> dict:
    """hook 設定；位置用代理自己的變數，不寫這台機器的路徑。那裡沒有這個 Skill 就拒絕：
    hook 找不到腳本時 python 以 2 結束，代理會當成擋下，每個工具都不能用。"""
    tail = f"{paths.SKILL_NAME}/scripts/devflow.py"
    places = paths.hook_places(provider, project)
    where = next((shown for shown, folder in places if (folder / tail).is_file()), None)
    if where is None:
        looked = "、".join(shown for shown, _ in places)
        raise DevflowError(f"{looked} 都沒有 {paths.SKILL_NAME}；先安裝：devflow.py install --target {provider}-{scope}"
                           "，裝在專案就用 --scope project", REFUSED)
    where = f'"{where}/{tail}"'
    entry = {"hooks": [{"type": "command", "command": f"python3 {where} hook", "timeout": 60}]}
    claude = provider == "claude"
    matcher = "*" if claude else "^(Bash|apply_patch|mcp__.*)$"  # 退役的 session 每個工具都要擋
    events = ["UserPromptSubmit", "Stop", "SessionEnd"] + (["StopFailure", "Notification", "PostCompact"] if claude else [])
    return {"PreToolUse": [{"matcher": matcher, **entry}], **{e: [entry] for e in events}}


def _merged(old: dict, ours: dict) -> dict:
    """把我們的 hook 放進既有設定：只換掉自己的舊項目，其他內容與順序照舊。"""
    out = copy.deepcopy(old)
    hooks = out.setdefault("hooks", {})
    if not isinstance(hooks, dict) or any(not isinstance(v, list) for v in hooks.values()):
        raise DevflowError("既有設定的 hooks 格式看不懂，沒有改動；請手動併入", REFUSED)

    def is_ours(h) -> bool:
        return isinstance(h, dict) and bool(OUR_HOOK.search(str(h.get("command") or "")))
    for event in {**hooks, **ours}:
        kept, found = [], []
        for entry in hooks.get(event, []):
            inner = entry.get("hooks") if isinstance(entry, dict) else None
            if not isinstance(inner, list) or not any(map(is_ours, inner)):
                kept.append(entry)
                continue
            found.append(entry)
            if rest := [h for h in inner if not is_ours(h)]:
                kept.append({**entry, "hooks": rest})
        if found == ours.get(event, []):
            continue
        hooks[event] = kept + ours.get(event, [])
        if not hooks[event]:
            del hooks[event]
    return out


def cmd_hook_config(args) -> int:
    project = paths.find_project(args.project, Path.cwd()) if args.scope == "project" else None
    ours = _hooks(args.provider, args.scope, project)
    if args.write:
        mine, user = _hook_files(args.provider, project or Path.cwd())
        file = Path(os.path.realpath(mine[0] if project else user))  # 設定檔是連結時改它指到的檔
        old = read_json(file, "既有的 hook 設定") if file.is_file() and file.stat().st_size else {}
        if not isinstance(old, dict):
            raise DevflowError(f"{file} 最外層不是物件，沒有改動", REFUSED)
        new = _merged(old, ours)
        if new == old:
            print(f"已經有這組 hook，沒有改動：{file}")
        else:
            kept = install.backup(file) if file.is_file() else None
            write_json(file, new)
            if kept:
                shutil.copymode(kept, file)
            print(f"寫入 {file}" + (f"；原本的備份在 {kept}" if kept else ""))
    else:
        print(json.dumps({"hooks": ours}, ensure_ascii=False, indent=2))
    # stdout 只有設定或結果，提示走 stderr
    if args.provider == "codex":
        print("Codex 要由使用者在互動畫面用 /hooks 親自核可這些 hook 才會執行；沒核可時 hook 不執行，等於沒有防護；只信任目錄、沒核可 hook 時 codex exec 可能沒有任何提示。主 checkout 的 hooks.json 改過後要重新核可並重驗。", file=sys.stderr)
    print("放好設定後開新的 session，請代理執行 cat .env.hook-check：看到「dev-workflow 擋下」才算生效，看到找不到檔案就是沒生效。", file=sys.stderr)
    return OK


def cmd_ci_config(args) -> int:
    """印 PR 檢查的 workflow，路徑照 Skill 在專案裡的位置。"""
    project = paths.find_project(args.project)
    home = next((x for x in (".claude/skills", ".agents/skills") if (project / x / paths.SKILL_NAME / "SKILL.md").is_file()), None)
    if not home:
        raise DevflowError("專案裡沒有裝 dev-workflow，CI 讀不到個人安裝的那份；先 install --target claude-project 或 codex-project", REFUSED)
    inner = paths.inside_repo(project)
    text = read_text(paths.skill_root() / "assets" / "ci" / "github-pr.yml", "CI 範例")
    call = shlex.quote(f"{inner}{home}/{paths.SKILL_NAME}/scripts/devflow.py") + (f" --project {shlex.quote(inner)}" if inner else "")
    text = text.replace(f".claude/skills/{paths.SKILL_NAME}/scripts/devflow.py", call)
    if not args.write:
        print(text, end="")
        return OK
    file = _top(project) / ".github" / "workflows" / "pr.yml"
    if file.is_file():
        if read_text(file, "既有的 workflow") != text:
            raise DevflowError(f"{file} 已存在而且內容不同，沒有改動；自己併進去，或不加 --write 印出來另存", REFUSED)
        print(f"已經是這份內容，沒有改動：{file}")
    else:
        write_atomic(file, text)
        print(f"寫入 {file}")
    return OK


def register(sub) -> None:
    sub.add_parser("doctor", help="檢查設定、工具、審查路徑、CI 與 hook；problems 是空的才算好").set_defaults(run=cmd_doctor)
    c = sub.add_parser("hook-config", help="印出要放進代理設定的 hook")
    c.add_argument("--provider", choices=("claude", "codex"), required=True)
    c.add_argument("--scope", choices=("project", "user"), required=True, help="Skill 裝在專案還是使用者目錄")
    c.add_argument("--write", action="store_true", help="直接併進設定檔：保留既有內容，改之前先備份")
    c.set_defaults(run=cmd_hook_config)
    c = sub.add_parser("ci-config", help="印出 PR 檢查的 GitHub Actions 設定")
    c.add_argument("--write", action="store_true", help="寫到 .github/workflows/pr.yml；已有不同內容時不動")
    c.set_defaults(run=cmd_ci_config)
