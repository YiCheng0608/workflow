"""接進專案的每一步：安裝、更新、還原、舊連結、init、doctor、hook-config --write、ci-config。"""

import json
import os
import shutil
import subprocess
import unittest

from helper import GIT, SKILL, Sandbox

ROOT = SKILL.parents[2]
OLD = ("auto-commit", "intake", "orchestrator", "runtime-preflight", "task-flow", "worktree-setup", "worktree-teardown")


def snapshot(folder):
    return {str(f.relative_to(folder)): os.readlink(f) if f.is_symlink() else f.read_bytes()
            for f in folder.rglob("*") if f.is_symlink() or f.is_file()}


class Installing(Sandbox):
    def setUp(self):
        super().setUp()
        self.repo(self.box / "甲 專案")
        self.skills = self.home / ".claude" / "skills"
        self.target = self.skills / "dev-workflow"

    def sh(self, *args, code=0, cwd=None, **env):
        done = subprocess.run(["bash", str(ROOT / "install.sh"), *map(str, args)], cwd=cwd or self.root, env={**self.env, **env},
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        self.err = done.stderr
        return done.stdout

    def undo(self):
        """照印出來的還原命令做。"""
        line = next(x for x in self.err.splitlines() if x.startswith("要還原："))
        subprocess.run(["sh", "-c", line.partition("：")[2]], env=self.env, check=True)

    def older(self):
        self.sh("--target", "claude-user")
        f = self.target / "scripts" / "devflow" / "__init__.py"
        f.write_text(f.read_text(encoding="utf-8").replace('__version__ = "', '__version__ = "0.'), encoding="utf-8")
        (self.target / "我改的.md").write_text("留著\n", encoding="utf-8")

    def test_every_target_from_a_subfolder_and_again(self):
        sub = self.root / "深 層"
        sub.mkdir()
        for target, folder in (("claude-project", self.root / ".claude"), ("codex-project", self.root / ".agents"),
                               ("claude-user", self.home / ".claude"), ("codex-user", self.home / ".agents")):
            place = folder / "skills" / "dev-workflow"
            self.assertEqual(self.sh("--target", target, cwd=sub).strip(), str(place))
            before = snapshot(folder)
            self.sh("--target", target, cwd=sub)
            self.assertIn("沒有改動", self.err)
            self.assertEqual(snapshot(folder), before)
            self.assertEqual([x.name for x in (folder / "skills").iterdir()], ["dev-workflow"])
        self.assertFalse((self.home / ".local").exists())
        other = self.repo(self.box / "乙", name="乙")
        self.sh("--target", "claude-project", "--project", other, cwd=self.box)
        self.assertTrue((other / ".claude" / "skills" / "dev-workflow" / "SKILL.md").is_file())

    def test_wrong_use_changes_nothing(self):
        self.assertIn("--target", (self.sh(code=64), self.err)[1])
        self.assertIn("--target", self.sh("--help"))
        self.sh("--uninstall", code=64)
        self.assertIn("--check", self.err)
        self.sh("--target", self.skills, code=64)
        self.sh("--target", "claude-user", code=2, PYTHON="沒有這個")
        self.sh("--target", "claude-project", cwd=ROOT, code=1)
        self.assertIn("來源重疊", self.err)
        self.assertFalse(self.skills.exists())

    def test_an_update_needs_replace_keeps_a_backup_and_can_be_undone(self):
        self.older()
        before = snapshot(self.target)
        self.sh("--target", "claude-user", code=1)
        self.assertIn("2 個檔不同", self.err)
        self.assertEqual(snapshot(self.target), before)
        self.assertIn("有 2 個檔和這一版不同", self.sh("--check"))
        self.sh("--target", "claude-user", "--replace")
        self.assertFalse((self.target / "我改的.md").exists())
        kept, = (self.home / ".local" / "state" / "dev-workflow" / "backups").iterdir()
        self.assertEqual(snapshot(kept / "dev-workflow"), before)
        self.undo()
        self.assertEqual(snapshot(self.target), before)
        self.sh("--target", "claude-user", "--replace")
        self.assertIn("和這一版相同", self.sh("--check"))

    def test_no_backup_no_change(self):
        self.older()
        before = snapshot(self.target)
        self.sh("--target", "claude-user", "--replace", code=2, XDG_STATE_HOME=str(self.root / "README.md"))
        self.assertIn("沒有改動", self.err)
        self.assertEqual(snapshot(self.target), before)

    def old_clone(self):
        clone = self.box / "舊 clone"
        shutil.copytree(SKILL, clone / ".claude" / "skills" / "dev-workflow", ignore=shutil.ignore_patterns("__pycache__"))
        self.skills.mkdir(parents=True)
        for name in (*OLD, "dev-workflow"):
            (self.skills / name).symlink_to(clone / ".claude" / "skills" / name)
        return clone

    def test_links_of_the_old_installer_are_reported_and_only_ours_is_replaced(self):
        clone = self.old_clone()
        mine = self.box / "別人的" / "intake"
        mine.mkdir(parents=True)
        (self.home / ".agents" / "skills").mkdir(parents=True)
        (self.home / ".agents" / "skills" / "intake").symlink_to(mine)
        out = self.sh("--check")
        self.assertIn("舊 Skill 的連結 7 個", out)
        self.assertEqual(out.count("已失效"), 7)
        self.assertNotIn("別人的", out)
        before = snapshot(clone)
        self.sh("--target", "claude-user", code=1)
        self.assertIn("舊安裝方式的連結", self.err)
        self.sh("--target", "claude-user", "--replace")
        self.assertIn("另有 7 個", self.err)
        self.assertFalse(self.target.is_symlink())
        self.assertEqual(snapshot(clone), before)
        self.assertTrue(all((self.skills / name).is_symlink() for name in OLD))
        self.undo()
        self.assertEqual(os.readlink(self.target), str(clone / ".claude" / "skills" / "dev-workflow"))
        shutil.rmtree(clone)  # clone 刪了：連結都失效，自己的仍認得出來
        self.assertIn("來源看不出是這個 repo", self.sh("--check"))
        self.sh("--target", "claude-user", "--replace")
        self.assertTrue((self.target / "SKILL.md").is_file())

    def test_old_links_are_found_when_claude_uses_another_folder(self):
        self.old_clone()
        out = self.sh("--check", CLAUDE_CONFIG_DIR=str(self.box / "另 設"))
        self.assertIn("舊 Skill 的連結 7 個", out)
        self.assertIn("claude-user（預設位置）：連結", out)

    def test_a_link_to_something_else_is_left_alone(self):
        other = self.box / "別的"
        other.mkdir()
        self.skills.mkdir(parents=True)
        self.target.symlink_to(other)
        self.sh("--target", "claude-user", "--replace", code=1)
        self.assertIn("不動它", self.err)
        self.assertEqual(os.readlink(self.target), str(other))

    def test_a_shared_skill_folder_is_installed_once(self):
        (self.root / ".claude" / "skills").mkdir(parents=True)
        (self.root / ".agents").mkdir()
        (self.root / ".agents" / "skills").symlink_to("../.claude/skills")
        self.sh("--target", "claude-project")
        self.sh("--target", "codex-project")
        self.assertIn("沒有改動", self.err)
        self.assertIn("codex-project：和 claude-project 是同一個目錄", self.sh("--check"))


class Init(Sandbox):
    def fresh(self, url, branch="main", name="新 專案"):
        """剛 clone 下來、還沒有設定的專案。"""
        root = self.repo(self.box / name, {"project_id": name}, name="x", branch=branch)
        self.git("rm", "-rqf", ".devflow")
        (root / "src").mkdir()
        (root / "src" / "a.py").write_text("x\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", "clean")
        if url:
            self.git("remote", "set-url", "origin", url)
        else:
            self.git("remote", "remove", "origin")
        return root

    def init(self, *args, **kw):
        self.said = self.cli("init", *args, **kw)
        return json.loads((self.root / ".devflow" / "workflow.json").read_text(encoding="utf-8"))

    def test_repo_and_base_branch_come_from_git(self):
        for i, url in enumerate(("git@github.com:o/my.app.git", "https://github.com/o/my.app", "ssh://git@ssh.github.com:443/o/my.app.git",
                                 "https://user:token@github.com/o/my.app.git/")):
            with self.subTest(url):
                self.fresh(url, name=f"p{i}")
                data = self.init()
                self.assertEqual((data["github_repo"], data["base_branch"], data["remote"], data["governance_issue"]), ("o/my.app", "main", "origin", 0))
                self.assertNotIn("token", json.dumps(data))

    def test_the_default_branch_of_the_remote_wins(self):
        self.fresh("https://github.com/o/a")
        self.git("update-ref", "refs/remotes/origin/master", "HEAD")
        self.git("update-ref", "refs/remotes/origin/develop", "HEAD")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
        self.assertEqual(self.init()["base_branch"], "develop")

    def test_without_a_remote_head_only_a_clear_answer_is_taken(self):
        def no_head():  # 新版 git 的 fetch 會自己建
            (self.root / ".git" / "refs" / "remotes" / "origin" / "HEAD").unlink(missing_ok=True)
        self.fresh("https://github.com/o/a", branch="develop")
        no_head()
        self.assertEqual(self.init()["base_branch"], "develop")
        self.fresh("https://github.com/o/a", branch="develop", name="兩條")
        self.git("update-ref", "refs/remotes/origin/feature", "HEAD")
        no_head()
        self.assertNotIn("base_branch", self.init())
        self.assertIn("主線：看不出來", self.said)

    def test_what_git_does_not_know_is_asked_for(self):
        for url in ("", "https://gitlab.com/o/a.git", "https://notgithub.com/o/a.git"):
            with self.subTest(url):
                self.fresh(url, name=f"n{len(url)}")
                self.assertNotIn("github_repo", self.init())
                self.assertIn("看不出來", self.said)
                self.assertIn("github_repo 沒有設", " ".join(self.js("doctor", code=2)["problems"]))
        self.fresh("", name="給")
        data = self.init("--github-repo", "o/b", "--base-branch", "trunk", "--provider", "codex", "--backend", "git")
        self.assertEqual((data["github_repo"], data["base_branch"], data["dispatch"]), ("o/b", "trunk", {"backend": "git", "provider": "codex"}))

    def test_a_profile_lends_rules_not_identity(self):
        self.fresh("https://github.com/o/a")
        data = self.init("--profile", "stock-lab")
        for key in ("data_dir_name", "project_number", "coordinator_mark"):
            self.assertNotIn(key, data)
        self.assertEqual((data["name"], data["github_repo"], data["governance_issue"]), ("新 專案", "o/a", 0))
        self.assertNotIn("list_issue", data["research"])
        self.assertIn("backend/alembic/", data["review"]["high_risk_paths"])
        self.fresh("git@github.com:YiCheng0608/stock-lab.git", name="本尊")
        self.assertEqual(self.init("--profile", "stock-lab")["data_dir_name"], "stock-lab-data")

    def test_a_second_run_changes_nothing(self):
        self.fresh("https://github.com/o/a")
        first = self.init("--product", "src/")
        self.assertEqual(self.init("--product", "lib/", "--github-repo", "x/y"), first)
        self.assertIn("沒有寫入", self.said)

    def test_until_product_paths_are_set_nothing_counts_as_documentation(self):
        self.fresh("https://github.com/o/a")
        self.init("--backend", "git")
        self.assertIn("第 2 類", self.cli("triage", "src/a.py"))
        self.assertIn("第 1 類", self.cli("triage", ".github/workflows/ci.yml"))
        out = self.js("doctor", code=2)
        self.assertEqual(len(out["problems"]), 1, out["problems"])
        self.assertIn("src/", out["problems"][0])
        f = self.root / ".devflow" / "workflow.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        for paths, level in ((["src/"], 2), (["!*"], 3)):
            data["review"]["product_paths"] = paths
            f.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(self.js("doctor")["problems"], [])
            self.assertIn(f"第 {level} 類", self.cli("triage", "src/a.py"))
            self.assertIn("第 3 類", self.cli("triage", "README.md"))


class Doctor(Sandbox):
    CI = "name: CI\non:\n  push:\n    branches: [master]\n  pull_request:\njobs:\n  test:\n    strategy:\n      matrix:\n        v: [1]\n    steps: []\n  required:\n    steps:\n      - name: 不是 job\n  x:\n    name: pr\n"

    def look(self, code=0, files=None, **review):
        here = f"p{len(list(self.box.iterdir()))}"
        config = {"project_id": here, "data_dir_name": here, "dispatch": {"backend": "git"}, "review": {"product_paths": ["src/"], "high_risk_paths": ["ops/", ".devflow/workflow.json", ".github/workflows/"], **review}}
        self.repo(self.box / here, config)
        for name, text in {"src/a.py": "x", "ops/x": "x", ".github/workflows/ci.yml": self.CI, **(files or {})}.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text, encoding="utf-8")
        self.git("add", "-A")
        out = self.js("doctor", code=code)
        self.said = " ".join(out["problems"] + out["warnings"])
        return out

    def test_a_complete_project_only_lacks_the_hook(self):
        out = self.look()
        self.assertEqual(out["problems"], [])
        self.assertEqual(len(out["warnings"]), 1, out["warnings"])
        self.assertIn("沒有 hook", self.said)
        self.assertEqual(out["treated_as_docs"], {"README.md": 1})

    def test_paths_that_miss(self):
        self.look(product_paths=["src/", "lib"], high_risk_paths=["ops/"])
        self.assertIn("對不到任何已追蹤的檔：lib（", self.said)
        self.assertIn(".github/workflows/、.devflow/workflow.json", self.said)
        self.look(code=2, high_risk_paths=[])
        self.assertIn("high_risk_paths 沒設", self.said)

    def test_check_names(self):
        self.look(required_checks=["required", "test (1)", "pr"])
        self.assertNotIn("找不到同名", self.said)
        self.look(required_checks=["test", "不是 job", "lint"])
        self.assertIn("test、不是 job、lint 在", self.said)
        self.look(base_ci_workflow="Build")
        self.assertIn("「Build」不是任何 workflow", self.said)
        self.look(files={".github/workflows/ci.yml": self.CI.replace("  push:\n    branches: [master]\n", "")})
        self.assertIn("沒有在 push 時跑", self.said)

    STEPS = "name: CI\non: [push, pull_request]\njobs:\n  required:\n    steps:\n%s\n  pr:\n    runs-on: x\n"

    def test_a_step_with_a_name_and_uses_is_not_a_reusable_workflow(self):
        for steps in ("      - name: co\n        uses: actions/checkout@v4\n        with:\n          matrix: 1",
                      "      - uses: actions/checkout@v4\n        name: co",
                      "    - name: co\n      uses: actions/checkout@v4",
                      "      - run: |\n          matrix: x\n          uses: y"):
            with self.subTest(steps):
                self.look(files={".github/workflows/ci.yml": self.STEPS % steps})
                self.assertNotIn("找不到同名", self.said)
                self.look(files={".github/workflows/ci.yml": self.STEPS % steps}, required_checks=["required", "co", "lint"])
                self.assertIn("co、lint 在", self.said)
                self.assertIn("（有 required、pr）", self.said)

    def test_a_reusable_workflow_or_a_matrix_changes_the_name(self):
        for job in ("    uses: ./.github/workflows/t.yml", "    strategy:\n      fail-fast: false\n      matrix:\n        v: [1]",
                    "    strategy: {matrix: {v: [1]}}"):
            with self.subTest(job):
                ci = {".github/workflows/ci.yml": f"name: CI\non: push\njobs:\n  t:\n    name: 測試\n{job}\n"}
                self.look(files=ci, required_checks=["測試 / a" if "uses" in job else "測試 (1)"])
                self.assertNotIn("找不到同名", self.said)
                self.look(files=ci, required_checks=["測試", "t"])
                self.assertIn("測試、t 在", self.said)

    def test_only_the_trigger_counts_as_push(self):
        rest = "jobs:\n  required:\n    steps:\n      - run: docker push x\n  pr:\n    runs-on: x\n"
        for on, good in (("on: push", True), ("on: [pull_request, push]", True), ("on:\n  - push", True), ("on:\n- push", True), ("'on':\n  push:", True),
                         ("on: pull_request  # push 之後再加", False), ("on:\n  # push:\n  pull_request:\n    branches: [push]", False)):
            with self.subTest(on):
                self.look(files={".github/workflows/ci.yml": f"name: CI\n{on}\n{rest}"})
                self.assertEqual("沒有在 push 時跑" not in self.said, good)

    def test_a_personal_hook_without_its_skill_is_a_problem(self):
        self.look()
        for provider, env in (("claude", {}), ("codex", {}), ("claude", {"CLAUDE_CONFIG_DIR": str(self.box / "另 設")})):
            with self.subTest(provider, env=env):
                self.cli("install", "--target", f"{provider}-user", env=env)
                self.cli("hook-config", "--provider", provider, "--scope", "user", "--write", env=env)
                self.assertEqual(self.js("doctor", env=env)["problems"], [])
                place = (self.box / "另 設" if env else self.home / f".{'claude' if provider == 'claude' else 'agents'}") / "skills" / "dev-workflow"
                shutil.move(str(place), str(self.box / "移走"))
                self.assertIn(f"{place}，但那裡沒有 Skill", " ".join(self.js("doctor", env=env, code=2)["problems"]))
                shutil.move(str(self.box / "移走"), str(place))

    def test_a_project_without_ci(self):
        self.repo(self.box / "p")
        self.assertIn("沒有 .github/workflows", " ".join(self.js("doctor", env={"DEVFLOW_TOOL_ORCA": GIT})["warnings"]))

    def test_the_wrong_branch_or_repo(self):
        self.look()
        f = self.root / ".devflow" / "workflow.json"
        data = {**json.loads(f.read_text(encoding="utf-8")), "base_branch": "main"}
        f.write_text(json.dumps(data), encoding="utf-8")
        self.git("remote", "set-url", "origin", "https://github.com/o/other")
        out = self.js("doctor", code=2)
        self.assertIn("遠端的主線看來是 master", out["problems"][0])
        self.assertIn("origin 指到 o/other", " ".join(out["warnings"]))

    def test_hooks_and_files_that_worktrees_would_miss(self):
        self.look()
        self.cli("install", "--target", "codex-project")
        self.cli("hook-config", "--provider", "codex", "--scope", "project", "--write")
        f = self.root / ".devflow" / "workflow.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        data["dispatch"]["provider"] = "codex"
        f.write_text(json.dumps(data), encoding="utf-8")
        said = " ".join(self.js("doctor")["warnings"])
        self.assertIn("/hooks 核可", said)
        self.assertIn("還沒進 Git，派工另開的 worktree 裡不會有：.codex/hooks.json、.agents/skills/dev-workflow/SKILL.md", said)
        self.git("add", "-A")
        self.assertNotIn("還沒進 Git", " ".join(self.js("doctor")["warnings"]))
        shutil.rmtree(self.root / ".agents")
        self.assertIn("每個工具都會被擋", " ".join(self.js("doctor", code=2)["problems"]))


class WriteHooks(Sandbox):
    def setUp(self):
        super().setUp()
        self.repo(self.box / "專 案")

    def write_hook(self, provider="claude", scope="project", **kw):
        return self.cli("hook-config", "--provider", provider, "--scope", scope, "--write", **kw)

    def test_existing_settings_survive_and_reruns_do_nothing(self):
        self.cli("install", "--target", "claude-project")
        file = self.root / ".claude" / "settings.json"
        theirs = {"model": "opus", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "their-check"}]}],
                                             "Stop": [{"hooks": [{"type": "command", "command": "bell"}, {"type": "command", "command": 'python3 "/old/dev-workflow/scripts/devflow.py" hook'}]}]}}
        file.write_text(json.dumps(theirs), encoding="utf-8")
        file.chmod(0o600)
        self.assertIn("備份在", self.write_hook())
        new = json.loads(file.read_text(encoding="utf-8"))
        self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(new["model"], "opus")
        self.assertEqual(new["hooks"]["PreToolUse"][0], theirs["hooks"]["PreToolUse"][0])
        self.assertEqual(new["hooks"]["Stop"][0]["hooks"], [{"type": "command", "command": "bell"}])
        self.assertNotIn("/old/", json.dumps(new))
        ours, = new["hooks"]["PostCompact"]
        self.assertEqual(ours["hooks"], new["hooks"]["PreToolUse"][1]["hooks"])
        kept, = (self.home / ".local" / "state" / "dev-workflow" / "backups").rglob("settings.json")
        self.assertEqual(json.loads(kept.read_text(encoding="utf-8")), theirs)
        new["hooks"]["Stop"].append({"hooks": [{"type": "command", "command": "later"}]})
        text = json.dumps(new)
        file.write_text(text, encoding="utf-8")
        self.assertIn("沒有改動", self.write_hook())
        self.assertEqual(file.read_text(encoding="utf-8"), text)

    def test_an_older_hook_gains_the_compaction_event_and_keeps_theirs(self):
        self.cli("install", "--target", "claude-project")
        self.write_hook()
        file = self.root / ".claude" / "settings.json"
        old = json.loads(file.read_text(encoding="utf-8"))
        ours = old["hooks"].pop("PostCompact")
        theirs = {"matcher": "auto", "hooks": [{"type": "command", "command": "their-log"}]}
        old["hooks"]["PostCompact"] = [theirs]
        file.write_text(json.dumps(old), encoding="utf-8")
        self.assertIn("備份在", self.write_hook())
        new = json.loads(file.read_text(encoding="utf-8"))
        self.assertEqual(new["hooks"].pop("PostCompact"), [theirs, *ours])
        old["hooks"].pop("PostCompact")
        self.assertEqual(new, old)
        self.cli("install", "--target", "codex-project")
        self.write_hook("codex")  # Codex 從 rollout 讀，hooks.json 不變就不用重新核可
        self.assertNotIn("PostCompact", json.loads((self.root / ".codex" / "hooks.json").read_text(encoding="utf-8"))["hooks"])

    def test_what_cannot_be_read_is_not_touched(self):
        self.cli("install", "--target", "claude-project")
        file = self.root / ".claude" / "settings.json"
        for text, code in (("{ // 註解\n}", 2), ("[]", 1), ('{"hooks": []}', 1), ('{"hooks": {"Stop": {}}}', 1)):
            with self.subTest(text):
                file.write_text(text, encoding="utf-8")
                self.write_hook(code=code)
                self.assertEqual(file.read_text(encoding="utf-8"), text)

    def test_the_user_scope_writes_the_users_settings_through_a_link(self):
        real = self.box / "dotfiles" / "settings.json"
        real.parent.mkdir()
        real.write_text('{"a": 1}', encoding="utf-8")
        self.cli("install", "--target", "claude-user")
        link = self.home / ".claude" / "settings.json"
        link.symlink_to(real)
        self.write_hook(scope="user")
        self.assertTrue(link.is_symlink())
        self.assertEqual(sorted(json.loads(real.read_text(encoding="utf-8"))), ["a", "hooks"])
        self.cli("install", "--target", "codex-user")
        self.write_hook("codex", "user", env={"CODEX_HOME": str(self.box / "cx")})
        self.assertTrue((self.box / "cx" / "hooks.json").is_file())
        self.assertFalse((self.root / ".claude").exists() or (self.root / ".codex").exists())


class Monorepo(Sandbox):
    """專案在 repo 的子目錄：hook 與 CI 的位置都要帶上子目錄。"""

    def setUp(self):
        super().setUp()
        self.top = self.repo(self.box / "mono repo")
        self.root = self.top / "套件" / "乙 app"
        shutil.move(str(self.top / ".devflow"), str(self.box / "移走"))
        self.root.mkdir(parents=True)
        shutil.move(str(self.box / "移走"), str(self.root / ".devflow"))

    def test_the_codex_hook_and_the_ci_call_reach_the_skill(self):
        self.cli("install", "--target", "codex-project")
        out = json.loads(self.cli("hook-config", "--provider", "codex", "--scope", "project"))
        command = out["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        for text, code in (("ls", 0), ("git push --force", 2)):
            doc = json.dumps({"session_id": "e", "cwd": str(self.root), "tool_name": "Bash", "tool_input": {"command": text}})
            done = subprocess.run(["sh", "-c", command], cwd=self.root, env=self.env, input=doc, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(done.returncode, code, done.stderr)
        ci = self.cli("ci-config")
        self.assertNotIn(".claude/skills", ci.split("steps:")[1])
        line = next(x for x in ci.splitlines() if "pr-check" in x)
        call = line.strip().rstrip("\\").replace("pr-check", "triage README.md").replace("python3", f"python3 -B", 1)
        done = subprocess.run(["sh", "-c", call], cwd=self.top, env=self.env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_paths_are_written_from_the_repo_root(self):
        shutil.rmtree(self.root / ".devflow")
        self.cli("--project", ".", "init", "--backend", "git", "--product", "套件/乙 app/src/")
        (self.root / "src").mkdir()
        (self.root / "src" / "a.py").write_text("x", encoding="utf-8")
        (self.root / "說明.md").write_text("x", encoding="utf-8")
        self.git("add", "-A")
        data = json.loads((self.root / ".devflow" / "workflow.json").read_text(encoding="utf-8"))
        self.assertIn("套件/乙 app/.devflow/workflow.json", data["review"]["high_risk_paths"])
        out = self.js("doctor", code=2)
        self.assertEqual(out["problems"], ["github_repo 沒有設（owner/name），GitHub 命令與留言連結核對不能用"])
        self.assertIn("套件/乙 app/說明.md", out["treated_as_docs"])
        self.assertNotIn("套件/乙 app/src/", out["treated_as_docs"])


class CiConfig(Sandbox):
    def test_it_follows_the_install_and_refuses_a_personal_one(self):
        self.repo(self.box / "p")
        self.cli("install", "--target", "claude-user")
        self.cli("ci-config", "--write", code=1)
        self.assertFalse((self.root / ".github").exists())
        self.cli("ci-config", code=1)
        self.assertIn("CI 讀不到", self.err)
        self.cli("install", "--target", "codex-project")
        self.assertIn("python3 .agents/skills/dev-workflow/scripts/devflow.py pr-check", self.cli("ci-config"))
        self.cli("install", "--target", "claude-project")
        sample = (SKILL / "assets" / "ci" / "github-pr.yml").read_text(encoding="utf-8")
        self.assertEqual(self.cli("ci-config"), sample)
        file = self.root / ".github" / "workflows" / "pr.yml"
        self.assertIn("寫入", self.cli("ci-config", "--write"))
        self.assertEqual(file.read_text(encoding="utf-8"), sample)
        self.assertIn("沒有改動", self.cli("ci-config", "--write"))
        file.write_text("name: 我的\n", encoding="utf-8")
        self.cli("ci-config", "--write", code=1)
        self.assertEqual(file.read_text(encoding="utf-8"), "name: 我的\n")


if __name__ == "__main__":
    unittest.main()
