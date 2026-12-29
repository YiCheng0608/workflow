"""兩個布局不同的專案各走一次派工到結案；中途分別搬走專案與 Skill 並移除原位置，從別處啟動。"""

import json
import shutil
from pathlib import Path

from flow import AC3, Flow, body
from test_delivery import PR_BODY


class Lifecycle(Flow):
    def setUp(self):
        super(Flow, self).setUp()
        self.env["DEVFLOW_SESSION"] = "coord-1"
        self.comment_id = 1000000

    def project(self, name, path, branch, remote, source, config):
        base = {**self.BASE, "base_branch": branch, "remote": remote,
                "review": {"product_paths": [source], "high_risk_paths": ["ops/"], "required_checks": ["required", "pr"]}, **config}
        self.repo(path, base, name=name, branch=branch, remote=remote)
        self.branch, self.remote, self.source = branch, remote, source
        self.gh = {"issues": [self.issue(5)], "prs": [], "merged": [], "runs": [self.run_row(1, self.git("rev-parse", "HEAD"), branch=branch)]}
        self.threads = [self.issue(1, "治理", "治理單")]

    def move(self, old, new):
        self.assertIn(self.box, old.parents)  # 只搬測試自己建的
        new.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(new))
        self.assertFalse(old.exists())
        return new

    def go(self, trees, moved):
        """統籌都從別的目錄以 --project 啟動。"""
        installed = Path(self.cli("install", "--dest", self.box / "先裝 這裡").strip())
        self.script = installed / "scripts" / "devflow.py"
        away = self.box / "別處"
        away.mkdir(exist_ok=True)

        def cli(*args, **kw):
            return self.__class__.__mro__[1].cli(self, "--project", self.root, *args, cwd=away, **kw)
        run = self.cli
        self.cli = lambda *a, **kw: cli(*a, **kw)
        try:
            self.cli("coordinator", "start", "--terminal", "term_a")
            self.snap()
            self.dispatch(whitelist=f"`{self.source}`")
            tree = trees() / "task-5-fix"
            head = self.commit(f"{self.source}甲 乙.txt", cwd=tree)
            # 專案與 Skill 各搬到新位置，原位置不留
            self.root = self.move(self.root, moved)
            self.script = self.move(installed, self.box / "新 Skill 位置" / "任意名") / "scripts" / "devflow.py"
            tree = trees() / "task-5-fix" if (trees() / "task-5-fix").exists() else tree
            self.git("worktree", "repair", str(tree))
            review = self.comment(9, f"review：可合併，必修 0 項（head `{head}`）", mark=True)
            pr = self.pr(9, "task/5-fix", head, PR_BODY.format(memory="無"), [review], baseRefName=self.branch)
            self.gh["prs"] = [pr]
            self.snap()
            self.assertIn(f"--repo o/{self.NAME} --merge --match-head-commit {head}", self.cli("merge-check", 9))
            self.git("merge", "-q", "--no-ff", "-m", "Merge", "task/5-fix")
            merged = self.git("rev-parse", "HEAD")
            self.git("push", "-q", self.remote, self.branch)
            self.gh.update(issues=[], prs=[], merged=[{**pr, "state": "MERGED", "mergeCommit": {"oid": merged}}])
            self.gh["runs"].append(self.run_row(2, merged, branch=self.branch))
            self.threads.append(self.issue(5, text=body(AC3.replace("[ ]", "[x]")), state="CLOSED"))
            self.snap()
            self.cli("close", 5, "--apply")
            self.assertFalse(tree.exists())
            self.assertIn("已用 0／3", self.cli("patrol"))
        finally:
            self.cli = run

    def test_first_layout(self):
        self.NAME = "jia"
        self.project("jia", self.box / "專 案 甲", "master", "origin", "src/", {})
        self.go(lambda: self.box / "專 案 甲-worktrees" if (self.box / "專 案 甲-worktrees").exists() else self.root.parent, self.box / "搬 到" / "新 甲")

    def test_second_layout(self):
        self.NAME = "beta"
        self.project("beta", self.box / "深" / "層 目錄" / "beta", "main", "upstream", "程式 碼/核心/",
                     {"paths": {"data_dir": "../beta 資料", "worktree_dir": "../工作 樹", "task_dir": "../暫存", "research_index": "文件/題目.json"}})
        old = self.root.parent
        self.go(lambda: old / "工作 樹", old / "beta 改名")
        self.assertTrue((old / "beta 資料" / "logs" / "closed" / "5.json").is_file())

    def test_worktrees_share_one_data_directory(self):
        self.project("beta", self.box / "a" / "beta", "main", "upstream", "src/", {"paths": {"worktree_dir": "../遠/樹"}})
        (self.root / ".devflow" / "workflow.local.json").write_text(json.dumps({"paths": {"data_dir": "../我的 資料"}}), encoding="utf-8")
        tree = self.box / "很" / "遠" / "task-5-x"
        self.git("worktree", "add", "-q", "-b", "task/5-x", str(tree))
        for cwd in (self.root, tree):
            self.assertEqual(self.js("doctor", cwd=cwd)["paths"]["data"], str(self.box / "a" / "我的 資料"))


class HookSettings(Flow):
    def test_a_branch_cannot_loosen_its_own_hook(self):
        tree = self.box / "task-5-x"
        self.git("worktree", "add", "-q", "-b", "task/5-x", str(tree))
        f = tree / ".devflow" / "workflow.json"
        f.write_text(f.read_text(encoding="utf-8").replace("SECRET", "NOTHING"), encoding="utf-8")
        text = self.write("c.md", "回報：SECRET-1")
        self.cli("hook", cwd=tree, code=2, stdin=json.dumps({"session_id": "e", "cwd": str(tree), "tool_name": "Bash",
                                                              "tool_input": {"command": f"gh issue comment 5 --body-file '{text}'"}}))
        self.assertIn("outbound_patterns", self.err)
