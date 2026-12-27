"""代理的 hook：違反必守關卡的工具呼叫在執行前擋下。

讀 stdin 的 hook JSON（session_id、cwd、hook_event_name、tool_name、tool_input）。exit 2 擋下，理由在 stderr；
exit 0 放行。讀不懂輸入或設定時也是 exit 2：寧可擋下。專案沒有 .devflow/workflow.json 就不管。
擋得到的是代理工具的呼叫；寫成腳本檔再執行、或變數拼出來的命令看不到，由 CI 與主線規則補。
推送、API 與 MCP 的目標在 remote 判斷，.env 在 envfiles 判斷。"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

from . import authorize, config, coordinator, envfiles, paths, release, remote, shell, slots, talk
from .util import OK, REFUSED, DevflowError, epoch, iso, one_line, read_json, read_lines, read_text, write_json

DENY = 2
FILE_KEYS = ("file_path", "path", "notebook_path")
WRITES = ("Edit", "Write", "NotebookEdit", "MultiEdit", "apply_patch")
SHELL_TOOLS = ("Bash", "PowerShell", "Monitor", "shell", "local_shell", "exec_command")
NO_ENV = "不讀寫 .env 與代理的登入檔；要它的值時請使用者執行，key 看 .env.example"
STATE = "流程的狀態檔只由 devflow.py 寫"
# 帶到狀態檔也只是讀的命令；cp 這類只看目的地
READERS = {"", "cat", "head", "tail", "less", "more", "grep", "egrep", "fgrep", "zgrep", "rg", "jq", "ls", "wc", "stat", "file", "diff", "cmp", "shasum",
           "sha256sum", "md5", "md5sum", "test", "[", "[[", "echo", "printf", "cd", "pushd", "find", "sort", "uniq", "cut", "tr", "awk", "sed", "du",
           "readlink", "realpath", "basename", "dirname", "git", "gh", "column", "nl", "tac", "export", "for", "case", "orca",
           "rm", "rmdir", "unlink", "Remove-Item"}  # 刪除另由 remove 判斷
COPIES = ("cp", "mv", "ln", "install", "rsync", "scp", "ditto")
GIT_TAKES = ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--attr-source")
GIT_VERBS = {"add", "am", "apply", "archive", "bisect", "blame", "branch", "cat-file", "checkout", "cherry-pick", "clean", "clone", "commit", "config",
             "describe", "diff", "fetch", "for-each-ref", "format-patch", "gc", "grep", "init", "log", "ls-files", "ls-remote", "ls-tree", "merge",
             "merge-base", "mv", "notes", "pull", "push", "rebase", "reflog", "remote", "reset", "restore", "rev-list", "rev-parse", "revert", "rm",
             "shortlog", "show", "stash", "status", "submodule", "subtree", "switch", "symbolic-ref", "tag", "update-ref", "version", "worktree"}
COMPOSE_TAKES = ("-p", "--project-name", "-f", "--file", "--profile", "--env-file", "--project-directory", "--parallel", "--progress", "--ansi")
COMPOSE_CREATE = ("build", "create", "run", "scale", "up", "watch")


class Deny(Exception):
    pass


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

    def resolve(self, text: str, start: Path | None = None) -> Path:
        text = re.sub(r"^\$\{?HOME\}?(?=/|$)", "~", text)
        text = re.sub(r"^\$\{?DEVFLOW_DATA_DIR\}?(?=/|$)", lambda _: str(self.p.data_dir), text)
        try:
            return Path(os.path.realpath(paths.expand(text, start or self.cwd, self.p.env)))
        except DevflowError:  # 沒設的變數：看不出是哪裡
            return Path(os.path.realpath((start or self.cwd) / text))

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
        target = self.resolve(text)
        if envfiles.mention(text) or envfiles.is_name(target.name):
            raise Deny(NO_ENV)
        if not write:
            return
        self.written(text)
        here = self.branch(target.parent)
        if here and here[0] == self.p["base_branch"] and paths.main_checkout(here[1], self.p.tool("git")) == here[1] \
                and here[1] == paths.main_checkout(self.p.root, self.p.tool("git")):
            raise Deny(f"管理 checkout 在 {self.p['base_branch']} 上不直接改檔；開 worktree 或 branch")

    def written(self, text: str) -> None:
        """不管用哪個工具都不能直接寫的位置：狀態檔、工程師的記憶目錄。"""
        target, logs = self.resolve(text), Path(os.path.realpath(self.logs))
        if target == logs or logs in target.parents:
            raise Deny(STATE)
        claude = paths.install_targets(None, self.p.env)["claude-user"].parent / "projects"
        roots = {Path(os.path.realpath(claude)), Path(os.path.realpath(paths.home(self.p.env) / ".claude" / "projects"))}
        if any(r in target.parents and target.relative_to(r).parts[1:2] == ("memory",) for r in roots):
            mine = self.branch(self.cwd)
            if mine and mine[0].startswith("task/"):
                raise Deny("工程師不改記憶目錄；寫在 PR 本文「會過期的記憶」，由統籌結案時改")

    def search(self) -> None:
        """Grep 會打開 .gitignore 沒列的隱藏檔；Glob 只列名稱，樣式直接找 .env 才擋。"""
        for key in ("glob", "pattern"):
            if (key == "glob" or self.tool == "Glob") and envfiles.mention(str(self.input.get(key) or "")):
                raise Deny("不搜 .env")
        folder = self.resolve(str(self.input.get("path") or "."))
        if self.tool == "Glob" or not folder.is_dir() or self.input.get("type"):
            return
        globs = str(self.input.get("glob") or "").split()
        only, skip = [g for g in globs if not g.startswith("!")], [g[1:] for g in globs if g.startswith("!")]
        listed = slots.git(self.p, "ls-files", "-co", "--exclude-standard", cwd=folder, check=False).splitlines() if self.branch(folder) else None
        try:
            found = envfiles.under(folder, listed)
        except ValueError:
            raise Deny("目錄太大，看不出會不會搜到 .env；改小範圍") from None
        for name in {x.rsplit("/", 1)[-1] for x in found}:
            if (not only or any(envfiles.fits(g, name) for g in only)) and not any(envfiles.fits(g, name) for g in skip):
                raise Deny(f"會搜到 {name}；用 glob 指定要的檔，或把它列進 .gitignore")

    # --- shell

    def command(self, text: str) -> None:
        try:
            found = shell.split(text)
        except shell.Unreadable as e:
            raise Deny(f"讀不懂這段命令（{e}），無法確認沒有違規；拆開或改寫") from None
        known = shell.assigned(text)
        for words in found:
            words = shell.Command([shell.fill(w, known) for w in words], [(op, shell.fill(w, known)) for op, w in words.redirects])
            name, rest = words[0], words[1:]
            if name in ("cd", "pushd") and rest:  # 後面的相對路徑從這裡算
                self.cwd = self.resolve(rest[-1])
            if why := envfiles.denial(words, text, self.resolve):
                raise Deny(f"{NO_ENV}（{why}）")
            self.writes(words, text)
            check = {"git": self.git, "gh": self.gh, "docker": self.docker, "docker-compose": self.compose, "orca": self.orca,
                     "rm": self.remove, "rmdir": self.remove, "mv": lambda r: self.remove(remote.options(r, ("-t", "--target-directory", "-S"))[0][:-1] or r),
                     "Remove-Item": self.remove, "unlink": self.remove, "find": self.find}.get(name)
            if check:
                check(rest)
            elif name in ("curl", "wget", "http", "https", "xh") and (why := remote.http(self.p, rest)):
                raise Deny(why)
            if any(w.endswith("devflow.py") for w in words):
                self.devflow(words)
            self.deploy(words)

    def writes(self, words: shell.Command, text: str) -> None:
        """重新導向與會寫檔的命令，不能寫到狀態檔與記憶目錄。"""
        for op, target in words.redirects:
            if ">" in op:
                self.written(target)
        name, rest = words[0], words[1:]
        short = "".join(w[1:] for w in rest if re.fullmatch(r"-[A-Za-z]+(?:\..*)?", w))
        edits = name in ("sed", "perl") and ("i" in short or any(w.startswith("--in-place") for w in rest)) or name == "sort" and "o" in short
        if any(w.endswith("devflow.py") for w in words[:3]) or name in READERS and not edits:
            return
        if envfiles.INTERPRETER.match(name) and not edits:
            spots = (str(self.logs), str(self.logs.resolve()), f"{self.p.data_dir.name}/logs/")
            if ({"-c", "-e", "-p", "-", "--eval"} & set(rest) or "<<" in text) and any(x in text for x in spots):
                raise Deny(f"{STATE}；要讀用 cat 或 jq")
            return
        names, found = remote.options(rest, ("-t", "--target-directory") if name in COPIES else ())
        into = found.get("-t", []) + found.get("--target-directory", []) if name in COPIES else []
        names = into or names[-1:] if name in COPIES else names
        for w in names:
            self.written(w.partition("=")[2] if name == "dd" else w)

    def devflow(self, words: list[str]) -> None:
        if "authorize" in words and "grant" in words:
            raise Deny("本人授權只能由使用者在自己的終端機執行，代理轉述無效")

    def git(self, rest: list[str]) -> None:
        at, opts = self.cwd, []
        while rest and rest[0].startswith("-"):
            key, eq, value = rest[0].partition("=")
            rest = rest[1:]
            if key in GIT_TAKES and not eq and rest:
                value, rest = rest[0], rest[1:]
            if key == "-C":
                at = self.resolve(value, at)
            elif key in ("--git-dir", "--work-tree"):
                opts.append(f"{key}={value}")
            elif key == "-c":
                opts += ["-c", value]
        if not rest:
            return
        verb, args = rest[0], rest[1:]
        if verb not in GIT_VERBS and at.is_dir() and (alias := slots.git(self.p, *opts, "config", f"alias.{verb}", cwd=at, check=False)):
            if alias.startswith("!"):
                return self.command(shlex.join(["cd", str(at)]) + "\n" + alias[1:] + " " + shlex.join(args))
            words = shlex.split(alias)
            return self.git([*(["-C", str(at)] if at != self.cwd else []), *words, *args]) if words[:1] != [verb] else None
        _, found = remote.options(args)
        if verb == "clean" and {"-x", "-X"} & set(found):
            raise Deny("git clean -x／-X 會刪掉 .gitignore 內的資料與設定")
        if verb == "stash":
            what = args[0] if args and not args[0].startswith("-") else ""
            if what in ("pop", "clear"):
                raise Deny("stash 是所有 worktree 共用的；用 git stash apply <sha>，再找到自己那筆 drop")
            if what not in ("push", "apply", "list", "drop", "show", "create", "store", "branch"):
                raise Deny("裸 git stash 分不出是誰的；用 git stash push -u -m <唯一標記>")
        if verb in ("push", "send-pack") and (why := remote.push(self.p, args, at, opts)):
            raise Deny(why)
        if verb == "subtree" and (why := remote.subtree(self.p, args, at, opts)):
            raise Deny(why)
        moves = verb == "tag" and {"-d", "-f", "--delete", "--force"} & set(found) or verb == "update-ref"
        if moves and any(remote.is_release(self.p, a) for a in args):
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
                 "--add-label", "--base", "-B", "--head", "-H", "--milestone", "--author-email", "--method", "-X", "-f", "--field", "--raw-field", "--json", "--jq", "--input")
        names, found = remote.options(rest, takes)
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
            why, unread = remote.api(self.p, rest[rest.index("api") + 1:], self.resolve)
            if why:
                raise Deny(why)
            if unread:
                self.unread(unread)
        elif two == ("release", "delete"):
            if why := remote.release_delete(self.p, "".join(names[2:3]), found):
                raise Deny(why)
        elif two == ("alias", "set") and len(names) > 3:
            what = names[3]
            self.command(what[1:]) if what.startswith("!") else self.gh(shlex.split(what))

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
        names, found = remote.options(rest, ("--environment", "--text", "--terminal", "--worktree", "--name", "--repo", "--title", "--command", "--base-branch"))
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

    def _project(self, before: list[str]) -> str:
        """compose 用最後一個 -p。"""
        found = remote.options([x if not x.startswith("--project-name") else x.replace("--project-name", "-p", 1) for x in before], COMPOSE_TAKES)[1]
        return (found.get("-p") or [self.p.env.get("COMPOSE_PROJECT_NAME", "")])[-1]

    def _test(self, name: str) -> bool:
        return any(re.match(rf"{re.escape(x)}\d+(?:$|[-_])", name) for x in self.p["environment"]["test_project_prefixes"])

    def docker(self, rest: list[str]) -> None:
        while rest and rest[0].startswith("-"):
            rest = rest[2:] if rest[0] in ("-H", "--host", "--context", "-c", "--config") else rest[1:]
        if not rest:
            return
        group = rest[0] in ("container", "image", "service") and rest[1:2] or rest
        if group[0] == "inspect" and re.search(r"Env|(?<!Host)Config\b(?!\.\w)|\$|^\s*$|json \.\s*\}", self._format(rest)):
            raise Deny("docker inspect 會印出容器的環境變數；用 --format 只取要的欄位")
        if rest[0] in ("exec", "run") or rest[:2] in (["container", "exec"], ["container", "run"]):
            self._prints_env(rest)
        if rest[0] == "compose" or rest[:2] == ["stack", "config"]:
            self.compose(rest[1:])
        elif rest[:2] in (["volume", "prune"], ["system", "prune"]):
            raise Deny("不跑 prune：會刪到別的任務或正式環境的資源")
        elif rest[:2] in (["image", "prune"], ["builder", "prune"]):
            self.by_hand("image 與 build cache 是所有任務共用的，工程師與審查不跑 prune；空間不夠由統籌清")
        elif rest[:2] in (["volume", "rm"], ["volume", "remove"]):
            for v in remote.options(rest[2:])[0]:
                if not self._test(v):
                    raise Deny(f"volume {v} 不是任務的資源；刪正式資料要使用者本人執行")

    @staticmethod
    def _format(rest: list[str]) -> str:
        found = remote.options(rest, ("-f", "--format"))[1]
        return (found.get("-f", []) + found.get("--format", []) + [""])[0]

    @staticmethod
    def _prints_env(rest: list[str]) -> None:
        if any(re.search(r"(?:^|[\s/;&|])(?:env|printenv)(?:$|[\s;&|])|/environ\b", w) for w in rest[1:]):
            raise Deny("會印出容器的環境變數（.env 的值）")

    def compose(self, rest: list[str]) -> None:
        at = next((i for i, w in enumerate(rest) if w in ("config", "convert", "exec", "run", *COMPOSE_CREATE, "down", "rm")
                   and not (i and rest[i - 1] in COMPOSE_TAKES)), len(rest))
        verb, after = "".join(rest[at:at + 1]), rest[at + 1:]
        if verb in ("config", "convert"):
            quiet = any(w in ("-q", "--quiet", "--no-interpolate", "--services", "--images")
                        and not (i and after[i - 1] in (*COMPOSE_TAKES, "-o", "--output", "--format", "--hash")) for i, w in enumerate(after))
            if not quiet or any(re.match(r"-o|--output|--environment$|--variables$|-[^=]*=(?:false|f|0)$", w, re.I) for w in after):
                raise Deny("compose config 會展開並印出 .env 的值；加 -q 或 --no-interpolate")
        if verb in ("exec", "run"):
            self._prints_env(rest[at:])
        i = next((i for i, w in enumerate(rest) if w in (*COMPOSE_CREATE, "down", "rm")
                  and not (i and rest[i - 1] in COMPOSE_TAKES)), None)
        if i is None:
            return
        name, verb = self._project(rest[:i]), rest[i]
        flags = remote.options(rest[i + 1:], ("-t", "--timeout"))[1]
        if verb in COMPOSE_CREATE and not self._test(name):
            raise Deny(f"compose project「{name or '沒指定'}」不是任務的；用 -p task-<issue>")
        if verb in ("down", "rm") and {"-v", "--volumes"} & set(flags) and not self._test(name):
            raise Deny(f"compose project「{name or '沒指定'}」的 volume 不是任務的，不能刪")

    def remove(self, rest: list[str]) -> None:
        for text in remote.options(rest)[0]:
            if text not in ("{}", ";", "+"):  # find -exec 的記號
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
            if self.tool in ("Glob", "Grep"):
                self.search()
            elif self.tool.startswith("mcp__"):
                self.mcp()

    def mcp(self) -> None:
        if why := remote.mcp(self.p, self.tool, self.input):
            raise Deny(why)
        for key, value in self.input.items():
            if isinstance(value, str) and re.search(r"path|file|glob|source", key, re.I) and envfiles.mention(value):
                raise Deny(NO_ENV)
        if re.match(r"(?:write|edit|create|move|delete|append|copy)", self.tool.rsplit("__", 1)[-1]) and "repo" not in self.input:
            for key in ("path", "file_path", "destination"):
                if isinstance(self.input.get(key), str):
                    self.written(self.input[key])
        body = self.input.get("body")
        if isinstance(body, str) and ("github" in self.tool.lower() or "repo" in self.input):
            if hits := talk.outbound(self.p, body):
                raise Deny("本文有不能送上 GitHub 的內容：" + "；".join(hits))
            if talk.marked(self.p, body) and not self.coordinator_now():
                raise Deny("統籌標記只有現任統籌能用")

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
    """印 hook 設定；位置用代理自己的變數，不寫這台機器的路徑。那裡沒有這個 Skill 就不印：
    hook 找不到腳本時 python 以 2 結束，代理會當成擋下，每個工具都不能用。"""
    tail = f"{paths.SKILL_NAME}/scripts/devflow.py"
    project = None
    if args.scope == "project":
        project = paths.find_project(args.project, Path.cwd())
    places = paths.hook_places(args.provider, project)
    where = next((shown for shown, folder in places if (folder / tail).is_file()), None)
    if where is None:
        looked = "、".join(shown for shown, _ in places)
        raise DevflowError(f"{looked} 都沒有 {paths.SKILL_NAME}；先安裝：devflow.py install --target {args.provider}-{args.scope}"
                           "（或這個 repo 的 install.sh），裝在專案就用 --scope project", REFUSED)
    where = f'"{where}/{tail}"'
    entry = {"hooks": [{"type": "command", "command": f"python3 {where} hook", "timeout": 60}]}
    claude = args.provider == "claude"
    matcher = "*" if claude else "^(Bash|apply_patch|mcp__.*)$"  # 退役的 session 每個工具都要擋
    events = ["UserPromptSubmit", "Stop", "SessionEnd"] + (["StopFailure", "Notification"] if claude else [])
    print(json.dumps({"hooks": {"PreToolUse": [{"matcher": matcher, **entry}], **{e: [entry] for e in events}}}, ensure_ascii=False, indent=2))
    # stdout 只有設定，提示走 stderr
    if not claude:
        print("Codex 要由使用者在互動畫面親自核可這些 hook 才會執行；沒核可時 codex exec 不提示，也不擋。", file=sys.stderr)
    print("放好設定後開新的 session，請代理執行 cat .env.hook-check：看到「dev-workflow 擋下」才算生效，看到找不到檔案就是沒生效。", file=sys.stderr)
    return OK


def register(sub) -> None:
    sub.add_parser("hook", help="代理的 hook 進入點（stdin 是 hook JSON）").set_defaults(run=cmd_hook)
    c = sub.add_parser("hook-config", help="印出要放進代理設定的 hook")
    c.add_argument("--provider", choices=("claude", "codex"), required=True)
    c.add_argument("--scope", choices=("project", "user"), required=True, help="Skill 裝在專案還是使用者目錄")
    c.set_defaults(run=cmd_snippet)
