"""路徑可攜性：兩個不同布局的專案、中文空格、異地啟動、搬移後原位置已移除。"""

import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from helper import GIT, SKILL, Sandbox


class TwoProjects(Sandbox):
    """甲：一般 repo，設定在根目錄，用預設位置。
    乙：monorepo 的子目錄，自己的分支名、資料、worktree 與研究目錄，用另一種安裝位置。"""

    def setUp(self):
        super().setUp()
        self.a = self.repo(self.box / "工作 區" / "甲 專案", name="甲 專案")
        mono = self.box / "elsewhere" / "mono repo"
        self.repo(mono, name="mono")
        shutil.rmtree(mono / ".devflow")
        self.git("branch", "main")
        self.git("push", "-q", "origin", "main")
        self.b = mono / "套件" / "乙 app"
        (self.b / ".devflow").mkdir(parents=True)
        (self.b / "src" / "深 層").mkdir(parents=True)
        (self.b / ".devflow" / "workflow.json").write_text(json.dumps({
            "name": "beta", "project_id": "id-beta", "github_repo": "o/beta", "base_branch": "main",
            "paths": {"data_dir": "../../../狀態 beta", "worktree_dir": "${WT_ROOT}/beta trees",
                      "research_index": "研究/題目.json"},
            "dispatch": {"backend": "git"}, "review": {"product_paths": ["套件/乙 app/src/"], "high_risk_paths": [".github/workflows/"]},
        }, ensure_ascii=False), encoding="utf-8")
        self.env["WT_ROOT"] = str(self.box / "樹 根")

    def install(self, folder):
        out = self.cli("--project", self.a, "install", "--dest", folder).strip()
        return Path(out)

    def places(self, project_args=(), **kw):
        # orca 不一定裝在跑測試的主機；這裡只看解析到的位置
        kw.setdefault("env", {})["DEVFLOW_TOOL_ORCA"] = GIT
        return self.js(*project_args, "doctor", **kw)["paths"]

    def test_each_layout_resolves_its_own_places(self):
        a = self.places(cwd=self.a)
        self.assertEqual(a["project"], str(self.a))
        self.assertEqual(a["data"], str(self.home / "甲 專案-data"))
        self.assertEqual(a["worktrees"], str(self.a.parent / "甲 專案-worktrees"))
        b = self.places(cwd=self.b / "src" / "深 層")
        self.assertEqual(b["project"], str(self.b))
        self.assertEqual(b["data"], str(self.box / "elsewhere" / "狀態 beta"))
        self.assertEqual(b["worktrees"], str(self.box / "樹 根" / "beta trees"))
        self.assertEqual(b["research_index"], str(self.b / "研究" / "題目.json"))

    def test_started_elsewhere_gives_the_same_places(self):
        away = self.box / "別的 地方"
        away.mkdir()
        here = self.places(cwd=self.b)
        self.assertEqual(self.places(("--project", self.b), cwd=away), here)
        self.assertEqual(self.places(("--project", os.path.relpath(self.b, away)), cwd=away), here)
        self.assertEqual(self.places(cwd=away, env={"DEVFLOW_PROJECT": str(self.b)}), here)

    def test_no_project_found_says_how_to_name_one(self):
        away = self.box / "空"
        away.mkdir()
        self.cli("doctor", cwd=away, code=2)
        self.assertIn("--project", self.err)
        self.cli("--project", self.box / "沒有", "doctor", cwd=away, code=2)
        self.assertIn("不存在", self.err)

    def test_skill_moves_and_its_old_places_are_gone(self):
        first = self.install(self.box / "裝 一" / "skills")
        self.script = first / "scripts" / "devflow.py"
        before = self.places(cwd=self.a)
        second = self.box / "搬 後" / "技能" / "dev-workflow"
        second.parent.mkdir(parents=True)
        shutil.move(str(first), str(second))
        shutil.rmtree(self.box / "裝 一")
        self.script = second / "scripts" / "devflow.py"
        after = self.places(cwd=self.a)
        self.assertEqual(after.pop("skill"), str(second))
        self.assertEqual(after.pop("templates"), str(second / "assets" / "templates"))
        before.pop("skill"), before.pop("templates")
        self.assertEqual(after, before)

    def test_project_moves_and_keeps_its_state(self):
        for project, cwd in ((self.a, self.a), (self.b, self.b)):
            self.places(cwd=cwd)
        old_data = self.places(cwd=self.a)["data"]
        (Path(old_data) / "logs" / "mark").write_text("留著", encoding="utf-8")
        new = self.box / "新 家" / "改名 後"
        new.parent.mkdir()
        shutil.move(str(self.a), str(new))
        self.assertFalse(self.a.exists())
        moved = self.places(cwd=new)
        self.assertEqual(moved["project"], str(new))
        self.assertEqual(moved["main_checkout"], str(new))
        self.assertEqual(moved["data"], old_data)  # 名稱在設定裡，不跟目錄名走
        self.assertTrue((Path(moved["data"]) / "logs" / "mark").exists())
        self.assertNotIn(str(self.a), json.dumps(moved, ensure_ascii=False))

    def test_both_moved_together_with_a_symlinked_install(self):
        real = self.install(self.box / "實 體")
        shutil.move(str(self.box / "elsewhere"), str(self.box / "搬 mono"))
        project = self.box / "搬 mono" / "mono repo" / "套件" / "乙 app"
        real2 = self.box / "實體 二"
        shutil.move(str(real), str(real2))
        link = self.home / ".claude" / "skills" / "dev-workflow"
        link.parent.mkdir(parents=True)
        link.symlink_to(real2, target_is_directory=True)
        self.script = link / "scripts" / "devflow.py"
        places = self.places(("--project", project), cwd=self.home)
        self.assertEqual(places["skill"], str(real2))
        self.assertEqual(places["data"], str(self.box / "搬 mono" / "狀態 beta"))

    def test_nothing_is_left_that_names_an_old_place(self):
        """設定、資料目錄與安裝後的 Skill 都不寫下專案或安裝的絕對路徑。"""
        target = self.install(self.box / "裝")
        self.script = target / "scripts" / "devflow.py"
        self.places(cwd=self.a)
        places = [self.a / ".devflow", self.home / "甲 專案-data", target]
        for folder in places:
            for file in folder.rglob("*"):
                if file.is_file():
                    text = file.read_text(encoding="utf-8")
                    self.assertNotIn(str(self.box), text, file)
                    self.assertNotIn(str(SKILL), text, file)


class Rules(Sandbox):
    def setUp(self):
        super().setUp()
        self.repo(self.box / "p", name="p")
        self.config = self.root / ".devflow" / "workflow.json"

    def configure(self, **extra):
        data = json.loads(self.config.read_text(encoding="utf-8"))
        self.config.write_text(json.dumps({**data, **extra}), encoding="utf-8")

    def test_the_shared_config_takes_no_absolute_path(self):
        for bad in ("/srv/data", "~/data", "C:\\data", "C:data", "\\\\host\\share"):
            with self.subTest(bad):
                self.configure(paths={"data_dir": bad})
                self.cli("doctor", code=2)
                self.assertIn("不能寫絕對路徑", self.err)

    def test_machine_places_go_in_the_local_file_or_the_environment(self):
        local = self.root / ".devflow" / "workflow.local.json"
        local.write_text(json.dumps({"paths": {"data_dir": str(self.box / "本機")}, "tools": {"orca": GIT}}))
        self.assertEqual(self.js("doctor")["paths"]["data"], str(self.box / "本機"))
        out = self.js("doctor", env={"DEVFLOW_DATA_DIR": str(self.box / "環境")})
        self.assertEqual(out["paths"]["data"], str(self.box / "環境"))
        self.assertEqual(out["tools"]["orca"], GIT)

    def test_an_unset_variable_is_an_error_not_an_empty_string(self):
        self.configure(paths={"data_dir": "${NOT_SET}/data"})
        self.cli("doctor", code=2)
        self.assertIn("NOT_SET", self.err)

    def test_tools_are_found_not_assumed(self):
        bin_ = self.box / "工具 箱"
        bin_.mkdir()
        tool = bin_ / "my orca"
        tool.write_text("#!/bin/sh\n")
        tool.chmod(0o755)
        self.assertEqual(self.js("doctor", env={"DEVFLOW_TOOL_ORCA": str(tool)})["tools"]["orca"], str(tool))
        out = self.js("doctor", env={"DEVFLOW_TOOL_ORCA": str(bin_ / "沒有")}, code=2)
        self.assertIn("不能執行", " ".join(out["problems"]))
        out = self.js("doctor", env={"PATH": str(bin_)}, code=2)
        self.assertIsNone(out["tools"]["git"])

    def test_two_projects_never_share_state(self):
        self.js("doctor", env={"DEVFLOW_TOOL_ORCA": GIT})
        self.repo(self.box / "q" / "p", name="p", config={"project_id": "another"})
        out = self.js("doctor", env={"DEVFLOW_TOOL_ORCA": GIT}, code=2)
        self.assertIn("屬於另一個專案", " ".join(out["problems"]))

    def test_the_data_directory_stays_out_of_the_project(self):
        self.configure(paths={"data_dir": "state"})
        out = self.js("doctor", env={"DEVFLOW_TOOL_ORCA": GIT}, code=2)
        self.assertIn("不能在專案裡面", " ".join(out["problems"]))

    def test_unknown_keys_and_wrong_types_are_refused(self):
        for extra, word in (({"slot": 3}, "不認得的鍵 slot"), ({"slots": "3"}, "slots 型別不對"),
                            ({"slots": True}, "slots 型別不對"), ({"review": {"required_checks": []}}, "不能是空的"),
                            ({"data_dir_name": "a/b"}, "單一名稱")):
            with self.subTest(word):
                keep = self.config.read_text(encoding="utf-8")
                self.configure(**extra)
                self.cli("doctor", code=2)
                self.assertIn(word, self.err)
                self.config.write_text(keep, encoding="utf-8")

    def test_init_from_a_profile_keeps_an_existing_config(self):
        new = self.box / "新"
        new.mkdir()
        subprocess.run([GIT, "init", "-q", str(new)], env=self.env, check=True)
        self.cli("init", "--profile", "stock-lab", "--name", "新", cwd=new)
        data = json.loads((new / ".devflow" / "workflow.json").read_text(encoding="utf-8"))
        self.assertEqual(data["environment"]["dispatch_quiet_windows"], [["21:30", "23:30"]])
        self.assertTrue(data["project_id"])
        self.cli("init", cwd=new)
        self.assertEqual(json.loads((new / ".devflow" / "workflow.json").read_text(encoding="utf-8")), data)

    def test_install_refuses_what_is_not_its_own(self):
        other = self.box / "s" / "dev-workflow"
        other.mkdir(parents=True)
        (other / "SKILL.md").write_text("---\nname: other\n---\n")
        self.cli("install", "--dest", self.box / "s", "--replace", code=1)
        self.assertIn("不覆蓋", self.err)
        shutil.rmtree(other)
        self.cli("install", "--dest", self.box / "s")
        self.cli("install", "--dest", self.box / "s")
        self.assertIn("沒有改動", self.err)
        self.assertEqual([p.name for p in (self.box / "s").iterdir()], ["dev-workflow"])
        out = self.cli("install", "--target", "claude-user", env={"CLAUDE_CONFIG_DIR": str(self.box / "cx")})
        self.assertEqual(out.strip(), str(self.box / "cx" / "skills" / "dev-workflow"))


class Source(unittest.TestCase):
    def test_every_setting_is_used(self):
        code = "\n".join(f.read_text(encoding="utf-8") for f in (SKILL / "scripts").rglob("*.py"))
        def walk(data):
            for key, value in data.items():
                if key.startswith("$"):
                    continue
                if isinstance(value, dict) and not value.get("$free"):
                    walk(value)
                self.assertRegex(code, rf"[\"']{key}[\"']", key)
        walk(json.loads((SKILL / "assets" / "workflow.default.json").read_text(encoding="utf-8")))

    def test_no_machine_path_is_written_in_the_skill(self):
        bad = re.compile(r"/Users/|/home/\w|[A-Za-z]:\\\\?Users|/opt/|/usr/local|\borca/workspaces\b")
        for file in SKILL.rglob("*"):
            if file.is_file() and "__pycache__" not in file.parts:
                for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
                    self.assertIsNone(bad.search(line), f"{file}:{number}: {line}")

    def test_only_the_standard_library_and_no_network(self):
        import ast
        allowed = getattr(sys, "stdlib_module_names", None)
        network = {"socket", "urllib", "http", "ftplib", "smtplib", "ssl", "asyncio"}
        for file in (SKILL / "scripts").rglob("*.py"):
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    names = [node.module]
                for top in {n.split(".")[0] for n in names} - {"devflow"}:
                    self.assertNotIn(top, network, file)
                    if allowed:
                        self.assertIn(top, allowed, file)


if __name__ == "__main__":
    unittest.main()
