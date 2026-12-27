"""代理的 hook：違反必守關卡的工具呼叫在執行前擋下。

讀 stdin 的 hook JSON（session_id、cwd、hook_event_name、tool_name、tool_input）。exit 2 擋下，理由在 stderr；
exit 0 放行。讀不懂輸入或設定時也是 exit 2：寧可擋下。專案沒有 .devflow/workflow.json 就不管。
擋得到的是代理工具的呼叫；寫成腳本檔再執行、或變數拼出來的命令看不到，由 CI 與主線規則補。"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

from . import authorize, config, coordinator, intake, paths, release, shell, slots, talk
from .util import OK, DevflowError, epoch, iso, one_line, read_json, read_lines, read_text, write_json

DENY = 2
FILE_KEYS = ("file_path", "path", "notebook_path")
WRITES = ("Edit", "Write", "NotebookEdit", "MultiEdit", "apply_patch")
SHELL_TOOLS = ("Bash", "PowerShell", "Monitor", "shell", "local_shell", "exec_command")
COMPOSE_CREATE = ("build", "create", "run", "scale", "up", "watch")


class Deny(Exception):
    pass


def is_env(text: str) -> bool:
    name = re.split(r"[/\\=:@]", text)[-1].strip("'\"")
    return name == ".env" or (name.startswith(".env.") and not name.endswith(".example"))


def options(words: list[str], takes: tuple = ()) -> tuple[list[str], dict[str, list[str]]]:
    """(位置參數, 選項 → 值)；takes 是後面要接值的選項。"""
    rest, found, i = [], {}, 0
    while i < len(words):
        w = words[i]
        if w.startswith("-") and w != "-":
            key, eq, value = w.partition("=")
            if not eq and key in takes and i + 1 < len(words):
                i += 1
                value = words[i]
            found.setdefault(key, []).append(value)
        else:
            rest.append(w)
        i += 1
    return rest, found


class Guard:
    def __init__(self, p, doc: dict, now: float):
        self.p, self.now = p, now
        self.cwd = Path(doc.get("cwd") or p.root)
        self.session = str(doc.get("session_id") or "")
        self.tool = str(doc.get("tool_name") or "")
        self.input = doc.get("tool_input") or {}
        self.notes: list[str] = []
        self.logs = p.logs

    def by_hand(self, text: str) -> None:
        """stock-lab 只靠人守的：預設放行並提醒代理，strict 才擋。"""
        if self.p["strict"]:
            raise Deny(text)
        self.notes.append(text)

    def resolve(self, text: str) -> Path:
        text = re.sub(r"^\$\{?HOME\}?(?=/|$)", "~", text)
        text = re.sub(r"^\$\{?DEVFLOW_DATA_DIR\}?(?=/|$)", lambda _: str(self.p.data_dir), text)
        try:
            return Path(os.path.realpath(paths.expand(text, self.cwd, self.p.env)))
        except DevflowError:  # 沒設的變數：看不出是哪裡
            return Path(os.path.realpath(self.cwd / text))

    def coordinator_now(self) -> bool:
        beat = coordinator.heartbeat(self.logs)
        return bool(beat) and beat["session_id"] == self.session

    def branch(self, folder: Path) -> tuple[str, Path] | None:
        """(branch, checkout)；不在 Git 裡是 None。"""
        while not folder.is_dir():
            folder = folder.parent
        top = slots.git(self.p, "rev-parse", "--show-toplevel", cwd=folder, check=False)
        return (slots.git(self.p, "symbolic-ref", "--quiet", "--short", "HEAD", cwd=folder, check=False), Path(top)) if top else None

    # --- 檔案工具

    def file(self, text: str, write: bool) -> None:
        if is_env(text):
            raise Deny("不讀寫 .env；要它的值時請使用者執行，key 看 .env.example")
        if not write:
            return
        target = self.resolve(text)
        if target.parent == Path(os.path.realpath(self.logs)) or Path(os.path.realpath(self.logs)) in target.parents:
            raise Deny("流程的狀態檔只由 devflow.py 寫")
        here = self.branch(target.parent)
        mine = self.branch(self.cwd)
        if here and here[0] == self.p["base_branch"] and paths.main_checkout(here[1], self.p.tool("git")) == here[1] \
                and here[1] == paths.main_checkout(self.p.root, self.p.tool("git")):
            raise Deny(f"管理 checkout 在 {self.p['base_branch']} 上不直接改檔；開 worktree 或 branch")
        claude = paths.install_targets(None, self.p.env)["claude-user"].parent / "projects"
        roots = {Path(os.path.realpath(claude)), Path(os.path.realpath(paths.home(self.p.env) / ".claude" / "projects"))}
        in_memory = any(r in target.parents and target.relative_to(r).parts[1:2] == ("memory",) for r in roots)
        if in_memory and mine and mine[0].startswith("task/"):
            raise Deny("工程師不改記憶目錄；寫在 PR 本文「會過期的記憶」，由統籌結案時改")

    # --- shell

    def command(self, text: str) -> None:
        try:
            found = shell.split(text)
        except shell.Unreadable as e:
            raise Deny(f"讀不懂這段命令（{e}），無法確認沒有違規；拆開或改寫") from None
        for words in found:
            name, rest = words[0], words[1:]
            if name in ("cd", "pushd") and rest:  # 後面的相對路徑從這裡算
                self.cwd = self.resolve(rest[-1])
            if any(is_env(w) for w in rest) and name not in ("echo", "printf", "git"):
                raise Deny("不讀寫 .env；要它的值時請使用者執行，key 看 .env.example")
            check = {"git": self.git, "gh": self.gh, "docker": self.docker, "docker-compose": lambda r: self.compose(r), "orca": self.orca,
                     "rm": self.remove, "rmdir": self.remove, "mv": lambda r: self.remove(options(r)[0][:-1]), "Remove-Item": self.remove, "unlink": self.remove, "find": self.find}.get(name)
            if check:
                check(rest)
            if any(w.endswith("devflow.py") for w in words):
                self.devflow(words)
            self.deploy(words)

    def devflow(self, words: list[str]) -> None:
        if "authorize" in words and "grant" in words:
            raise Deny("本人授權只能由使用者在自己的終端機執行，代理轉述無效")

    def git(self, rest: list[str]) -> None:
        while rest and rest[0].startswith("-"):
            rest = rest[2:] if rest[0] in ("-C", "-c", "--git-dir", "--work-tree") else rest[1:]
        if not rest:
            return
        verb, args = rest[0], rest[1:]
        short = "".join(a[1:] for a in args if re.fullmatch(r"-[A-Za-z]+", a))
        if verb == "clean" and re.search("[xX]", short):
            raise Deny("git clean -x／-X 會刪掉 .gitignore 內的資料與設定")
        if verb == "stash":
            what = args[0] if args and not args[0].startswith("-") else ""
            if what in ("pop", "clear"):
                raise Deny("stash 是所有 worktree 共用的；用 git stash apply <sha>，再找到自己那筆 drop")
            if what not in ("push", "apply", "list", "drop", "show", "create", "store", "branch"):
                raise Deny("裸 git stash 分不出是誰的；用 git stash push -u -m <唯一標記>")
        if verb == "push":
            names, _ = options(args, ("--repo", "-o", "--push-option"))
            refs = names[1:]
            if "f" in short or any(a.startswith("--force") or a == "--mirror" for a in args) or any(r.startswith("+") for r in refs):
                raise Deny("禁止強推（含 --force-with-lease 與 +refspec）")
            delete = "--delete" in args or "d" in short
            for r in refs:
                target = r.split(":", 1)[-1].removeprefix("refs/heads/").removeprefix("refs/tags/")
                if (delete or r.startswith(":")) and re.fullmatch(self.p["release"]["tag_pattern"], target):
                    raise Deny("推上後的發佈 tag 不移動、不刪；要修正就打下一個")
                if target in (self.p["base_branch"], *self.p["integration_branches"]):
                    raise Deny(f"{target} 只收 PR，不直接推")
        if verb == "tag" and re.search("[df]", short) or verb == "tag" and {"--delete", "--force"} & set(args):
            if any(re.fullmatch(self.p["release"]["tag_pattern"], a) for a in args):
                raise Deny("發佈 tag 不移動、不刪；要修正就打下一個")

    def unread(self, text: str) -> None:
        """本文讀不到：有設出站檢查就擋（不能確認沒有不該送的內容），沒設時和 stock-lab 一樣放行。"""
        if self.p["review"]["outbound_patterns"]:
            raise Deny(text)
        self.by_hand(text)

    def _body(self, found: dict, inline: tuple) -> str | None:
        """送出的本文；看不到內容時 None。"""
        files = found.get("--body-file", []) + found.get("-F", [])
        given = found.get("--body", []) + found.get("-b", [])
        if any(k in found for k in inline):
            if self.p["strict"] or not given or re.search(r"[$`]", given[-1]):
                self.unread("本文用 --body-file <檔>，才檢查得到內容")
                return None
            text = given[-1]
        elif not files:
            return None
        elif files[-1] == "-" or not self.resolve(files[-1]).is_file():
            self.unread("本文要在實際的檔案裡，--body-file 不能用管線或還不存在的檔")
            return None
        else:
            text = read_text(self.resolve(files[-1]), "本文")
        if hits := talk.outbound(self.p, text):
            raise Deny("本文有不能送上 GitHub 的內容：" + "；".join(hits))
        return text

    def gh(self, rest: list[str]) -> None:
        takes = ("--repo", "-R", "--body-file", "-F", "--body", "-b", "--match-head-commit", "--title", "-t", "--subject", "--label", "-l",
                 "--add-label", "--base", "-B", "--head", "-H", "--milestone", "--author-email", "--method", "-X", "-f", "--field", "--raw-field")
        names, found = options(rest, takes)
        two = tuple(names[:2])
        if two == ("pr", "merge") and "--help" not in found:
            self.merge(names[2:], found)
        elif two in (("issue", "comment"), ("pr", "comment"), ("pr", "review")):
            text = self._body(found, ("--body", "-b", "--editor", "--web"))
            if text is None:
                if two != ("pr", "review"):
                    self.by_hand("留言用 --body-file <檔>；先跑 devflow.py comment 產生")
                    self.commented()
                return
            number = names[2] if len(names) > 2 else ""
            if number.rstrip("/").rsplit("/", 1)[-1] != str(self.p["governance_issue"]) and not any(
                    talk.is_type(self.p, text, k) for k in talk.KINDS):
                self.by_hand("留言第一行要是固定前綴；先跑 devflow.py comment 產生")
            if talk.marked(self.p, text) and not self.coordinator_now():
                raise Deny("統籌標記只有現任統籌能用")
            if self.coordinator_now() and not talk.marked(self.p, text):
                self.by_hand("統籌的留言要用 devflow.py comment --role coordinator 產生")
            self.commented()
        elif two in (("issue", "create"), ("issue", "edit"), ("pr", "create"), ("pr", "edit")):
            self._body(found, ("--body", "-b", "--fill", "--fill-first", "--fill-verbose"))
        elif names[:1] == ["api"]:
            method = (found.get("--method", []) + found.get("-X", []) + ["" if not {"-f", "-F", "--field", "--raw-field", "--input"} & set(found) else "POST"])[0].upper()
            where = names[1] if len(names) > 1 else ""
            if method in ("PUT", "POST") and re.search(r"pulls/\d+/merge$", where):
                raise Deny("合併只走 gh pr merge，並先過 devflow.py merge-check")
            if method in ("POST", "PATCH") and re.search(r"/comments(/\d+)?$", where):
                self.unread("留言用 gh issue comment／gh pr comment --body-file")
            if where == "graphql" and any("mergePullRequest" in v for vs in found.values() for v in vs):
                raise Deny("合併不走 graphql")
            if where == "graphql" and any("addComment" in v for vs in found.values() for v in vs):
                self.unread("留言不走 graphql")

    def merge(self, names: list[str], found: dict) -> None:
        if {"--squash", "-s", "--rebase", "-r", "--admin", "--auto"} & set(found) or not {"--merge", "-m"} & set(found):
            raise Deny("只用 merge commit（--merge），不 squash、rebase、--admin 或 --auto")
        head = (found.get("--match-head-commit") or [""])[-1]
        number = names[0].rstrip("/").rsplit("/", 1)[-1] if names else ""
        rows, _ = read_lines(self.logs / "merge-evidence.jsonl")
        last = next((r for r in reversed(rows) if str(r.get("pr")) == number), None)
        limit = self.p["snapshot_max_age_minutes"] * 60
        if not last or last["head"] != head or self.now - (epoch(last["at"]) or 0) > limit or last["config"] != self.p.digest():
            raise Deny(f"PR #{number or '?'} 在 {limit // 60} 分鐘內沒有以這個 HEAD 過 merge-check；重跑後照它印的命令合併")
        if last["by"] != self.session:
            raise Deny("合併只由過了 merge-check 的那個統籌 session 做")
        if why := coordinator.refuse_reason(self.logs, self.session):
            raise Deny(why)

    def orca(self, rest: list[str]) -> None:
        names, found = options(rest, ("--text", "--terminal", "--worktree", "--name", "--repo", "--title", "--command", "--base-branch"))
        two = tuple(names[:2])
        if "--help" in found:
            return
        if two in (("worktree", "create"), ("worktree", "set")):
            if any(k.startswith("--parent-") for k in found) or (two[1] == "create" and "--no-parent" not in found):
                raise Deny("worktree 要獨立（--no-parent、不指定 parent）；派工用 devflow.py dispatch")
        if two == ("terminal", "send") and "--text" in found and self.coordinator_now():
            text = found["--text"][-1]
            shapes = [re.escape(self.p.text(k)) for k in ("comment_notice", "dispatch_notice", "wake_notice")]
            if not any(re.fullmatch(re.sub(r"\\\{\w+\\\}", r"\\S+", s), text) for s in shapes):
                self.by_hand("先在 Issue／PR 留言，terminal 只傳連結；用 devflow.py notify 取得命令")

    def _project(self, found: dict) -> str:
        return (found.get("-p", []) + found.get("--project-name", []) + [self.p.env.get("COMPOSE_PROJECT_NAME", "")])[0]

    def _test(self, name: str) -> bool:
        return any(re.match(rf"{re.escape(x)}\d", name) for x in self.p["environment"]["test_project_prefixes"])

    def docker(self, rest: list[str]) -> None:
        while rest and rest[0].startswith("-"):
            rest = rest[2:] if rest[0] in ("-H", "--host", "--context", "-c", "--config") else rest[1:]
        if not rest:
            return
        if rest[0] == "compose":
            self.compose(rest[1:])
        elif rest[:2] in (["volume", "prune"], ["system", "prune"]):
            raise Deny("不跑 prune：會刪到別的任務或正式環境的資源")
        elif rest[:2] in (["image", "prune"], ["builder", "prune"]):
            self.by_hand("image 與 build cache 是所有任務共用的，工程師與審查不跑 prune；空間不夠由統籌清")
        elif rest[:2] in (["volume", "rm"], ["volume", "remove"]):
            for v in options(rest[2:])[0]:
                if not self._test(v):
                    raise Deny(f"volume {v} 不是任務的資源；刪正式資料要使用者本人執行")

    def compose(self, rest: list[str]) -> None:
        i = next((i for i, w in enumerate(rest) if w in (*COMPOSE_CREATE, "down", "rm")
                  and not (i and rest[i - 1] in ("-p", "--project-name", "-f", "--file", "--profile", "--env-file"))), None)
        if i is None:
            return
        _, found = options(rest[:i], ("-p", "--project-name", "-f", "--file", "--profile", "--env-file"))
        name, verb = self._project(found), rest[i]
        flags = rest[i + 1:]
        if verb in COMPOSE_CREATE and not self._test(name):
            raise Deny(f"compose project「{name or '沒指定'}」不是任務的；用 -p task-<issue>")
        if (verb == "down" and any(w in ("-v", "--volumes") for w in flags) or verb == "rm" and any(re.fullmatch(r"-[a-z]*v[a-z]*", w) for w in flags)) and not self._test(name):
            raise Deny(f"compose project「{name or '沒指定'}」的 volume 不是任務的，不能刪")

    def remove(self, rest: list[str]) -> None:
        for text in options(rest)[0]:
            self.protected(text)

    def find(self, rest: list[str]) -> None:
        if "-delete" in rest or "rm" in rest:
            for text in rest:
                if text.startswith("-"):
                    break
                self.protected(text)

    def protected(self, text: str) -> None:
        plain = re.split(r"[*?\[]|(?<!\$)\{", text, maxsplit=1)[0]
        target = self.resolve(plain or ".")
        if plain != text and not plain.endswith("/"):  # app-d* 會展開到 app-data
            hits = [x for x in (self.p.data_dir, self.p.path("official_data"), self.p.path("backup_dir")) if x]
            target = next((Path(os.path.realpath(x)) for x in hits if os.path.realpath(x).startswith(str(target))), target)
        for key, label in ((None, "資料目錄"), ("official_data", "正式資料"), ("backup_dir", "備份")):
            x = self.p.data_dir if key is None else self.p.path(key)
            if x and paths.overlaps(target, Path(os.path.realpath(x))):
                try:
                    authorize.use(self.p, self.logs, "delete-official-data", str(target), self.now, f"刪 {text}")
                except DevflowError as e:
                    raise Deny(f"{label} {x} 不能刪：{e}") from None

    def deploy(self, words: list[str]) -> None:
        for key in ("deploy_command", "rollback_command"):
            # 認命令裡的腳本或程式，不認直譯器：bash x.sh、./x.sh、完整路徑都算
            want = [w for w in self.p["release"][key] if "{" not in w and not w.startswith("-")]
            want = [w for w in want if w not in (*shell.SHELLS, "python", "python3", "node", "py")] or want
            if not want or not all(any(w == x or w.endswith("/" + x.removeprefix("./")) or x.endswith("/" + w) for w in words) for x in want):
                continue
            rows, _ = read_lines(self.logs / release.EVIDENCE)
            limit = self.p["snapshot_max_age_minutes"] * 60
            ok = any(r["tag"] in " ".join(words) and self.now - (epoch(r["at"]) or 0) <= limit and r["config"] == self.p.digest() and r["by"] == self.session for r in rows)
            if not ok:
                raise Deny("這個 tag 剛才沒有過 release check；重跑後照它印的命令部署")
            if why := coordinator.refuse_reason(self.logs, self.session):
                raise Deny(why)

    # --- 進入點

    def commented(self) -> None:
        f = self.logs / "sessions" / f"{self.session}.json"
        if f.is_file():
            write_json(f, {**read_json(f, "session 狀態"), "commented": True})

    def before(self) -> None:
        if self.session in coordinator.retired(self.logs):
            raise Deny("這個 session 已換手，不能再呼叫任何工具；請使用者關掉這個分頁")
        if self.tool == "apply_patch":
            text = str(self.input.get("command") or self.input.get("input") or self.input.get("patch") or "")
            for target in re.findall(r"^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$", text, re.M):
                self.file(target.strip(), True)
        elif self.tool in SHELL_TOOLS:
            text = self.input.get("command") or self.input.get("cmd") or ""
            self.command(shlex.join(text) if isinstance(text, list) else str(text))
        else:
            for key in FILE_KEYS:
                if isinstance(self.input.get(key), str):
                    self.file(self.input[key], self.tool in WRITES)
            for key in ("glob", "pattern"):
                if self.tool in ("Glob", "Grep") and key in self.input and (key == "glob" or self.tool == "Glob") and is_env(str(self.input[key])):
                    raise Deny("不搜 .env")

    def turn(self, event: str, doc: dict) -> str:
        """工程師 session 的回合狀態；回合結束沒留言時提醒一次。"""
        here = self.branch(self.cwd)
        m = re.match(r"task/(\d+)(?:-|$)", here[0]) if here else None
        if not m or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.session):
            return ""
        f = self.logs / "sessions" / f"{self.session}.json"
        old = read_json(f, "session 狀態") if f.is_file() else {}
        said = bool(old.get("commented"))
        state = {"UserPromptSubmit": "working", "Stop": "stopped", "StopFailure": "failed", "SessionEnd": "ended", "Notification": "blocked"}.get(event)
        if event == "Notification" and doc.get("notification_type") not in ("permission_prompt", "elicitation_dialog"):
            return ""
        if not state:
            return ""
        remind = event == "Stop" and not said and not doc.get("stop_hook_active")
        self.p.claim()
        write_json(f, {"session_id": self.session, "issue": int(m[1]), "state": "working" if remind else state,
                       "commented": False if event == "UserPromptSubmit" else said,
                       "message": one_line(doc.get("last_assistant_message") or doc.get("message") or "", 500), "at": iso(self.now)})
        if remind:
            return json.dumps({"decision": "block", "reason": f"這一回合沒有在 Issue／PR 留言。要等統籌就留「{self.p.text('question')}」，有進度就留「{self.p.text('report')}」；都不需要就再結束一次。"}, ensure_ascii=False)
        return ""


def cmd_hook(args) -> int:
    try:
        doc = json.loads(sys.stdin.read())
        cwd = Path(doc.get("cwd") or os.getcwd())
        try:
            root = paths.find_project(args.project, cwd)
        except DevflowError:
            return OK
        if not (root / paths.CONFIG_DIR / paths.CONFIG).is_file():
            return OK
        # 用管理 checkout 的設定：工程師在自己分支放寬設定，不會放寬 hook
        main = paths.primary(root)
        p = config.Project(main if (main / paths.CONFIG_DIR / paths.CONFIG).is_file() else root)
        g = Guard(p, doc, args.now)
        event = doc.get("hook_event_name") or "PreToolUse"
        if event == "PreToolUse":
            g.before()
            if g.notes:
                text = "dev-workflow 人工核對（不擋）：" + "；".join(g.notes)
                print(json.dumps({"systemMessage": text, "hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}, ensure_ascii=False))
        elif text := g.turn(event, doc):
            print(text)
    except Deny as e:
        print(f"dev-workflow 擋下：{e}", file=sys.stderr)
        return DENY
    except DevflowError as e:
        print(f"dev-workflow 的 hook 判定不了，先擋下：{e}", file=sys.stderr)
        return DENY
    except Exception as e:  # 讀不懂的輸入：任何其他離開碼都會被當成放行
        print(f"dev-workflow 的 hook 出錯，先擋下：{type(e).__name__}: {e}", file=sys.stderr)
        return DENY
    return OK


def cmd_snippet(args) -> int:
    """印 hook 設定；位置用代理自己的變數，不寫這台機器的路徑。"""
    tail = f"{paths.SKILL_NAME}/scripts/devflow.py"
    where = {("claude", "project"): f'"$CLAUDE_PROJECT_DIR/.claude/skills/{tail}"', ("claude", "user"): f'"${{CLAUDE_CONFIG_DIR:-$HOME/.claude}}/skills/{tail}"',
             ("codex", "project"): f'"$(git rev-parse --show-toplevel)/.agents/skills/{tail}"', ("codex", "user"): f'"${{CODEX_HOME:-$HOME/.codex}}/skills/{tail}"'}[args.provider, args.scope]
    entry = {"hooks": [{"type": "command", "command": f"python3 {where} hook", "timeout": 60}]}
    claude = args.provider == "claude"
    matcher = "*" if claude else "^(Bash|apply_patch|mcp__.*)$"  # 退役的 session 每個工具都要擋
    events = ["UserPromptSubmit", "Stop", "SessionEnd"] + (["StopFailure", "Notification"] if claude else [])
    print(json.dumps({"hooks": {"PreToolUse": [{"matcher": matcher, **entry}], **{e: [entry] for e in events}}}, ensure_ascii=False, indent=2))
    return OK


def register(sub) -> None:
    sub.add_parser("hook", help="代理的 hook 進入點（stdin 是 hook JSON）").set_defaults(run=cmd_hook)
    c = sub.add_parser("hook-config", help="印出要放進代理設定的 hook")
    c.add_argument("--provider", choices=("claude", "codex"), required=True)
    c.add_argument("--scope", choices=("project", "user"), required=True, help="Skill 裝在專案還是使用者目錄")
    c.set_defaults(run=cmd_snippet)
