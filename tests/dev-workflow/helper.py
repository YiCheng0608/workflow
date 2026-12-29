"""測試共用：每個測試一個暫存區，自己的 HOME、專案與安裝位置，不碰使用者的檔。"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[2] / ".claude" / "skills" / "dev-workflow"
sys.path.insert(0, str(SKILL / "scripts"))
sys.dont_write_bytecode = True
GIT = shutil.which("git")
CACHE = os.environ.get("PYTHONPYCACHEPREFIX")  # run.py 給的暫存位置；原始碼目錄不留快取
NOW = "2026-12-28T10:00:00+08:00"  # 星期一


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.box = Path(os.path.realpath(tempfile.mkdtemp(prefix="devflow 測試 ")))
        self.addCleanup(shutil.rmtree, self.box, True)
        self.home = self.box / "家 目錄"
        self.home.mkdir()
        self.script = SKILL / "scripts" / "devflow.py"
        self.env = {
            "HOME": str(self.home), "PATH": os.environ["PATH"], "LANG": "en_US.UTF-8",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
        }
        if CACHE:
            self.env["PYTHONPYCACHEPREFIX"] = CACHE

    def git(self, *args, cwd=None):
        done = subprocess.run([GIT, *args], cwd=cwd or self.root, env=self.env, capture_output=True,
                              text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def repo(self, path, config=None, name="app", branch="master", remote="origin"):
        """一個有遠端的專案；遠端是暫存區裡的 bare repo。"""
        path.mkdir(parents=True)
        self.root = path
        self.git("init", "-q", "-b", branch)
        (path / "README.md").write_text("x\n", encoding="utf-8")
        data = {"name": name, "project_id": f"id-{name}", "github_repo": f"o/{name}",
                "review": {"product_paths": ["src/"], "high_risk_paths": ["ops/"]}, **(config or {})}
        (path / ".devflow").mkdir()
        (path / ".devflow" / "workflow.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", "init")
        origin = self.box / f"origin-{data['project_id']}.git"
        self.git("clone", "-q", "--bare", str(path), str(origin))
        self.git("remote", "add", remote, str(origin))
        self.git("fetch", "-q", remote)
        return path

    def cli(self, *args, cwd=None, env=None, stdin="", code=0, now=NOW):
        done = subprocess.run(
            [sys.executable, *([] if CACHE else ["-B"]), str(self.script), "--now", now, *map(str, args)],
            cwd=cwd or self.root, env={**self.env, **(env or {})}, input=stdin,
            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, code, f"{args}\n{done.stdout}\n{done.stderr}")
        self.err = done.stderr
        return done.stdout

    def js(self, *args, **kw):
        return json.loads(self.cli(*args, **kw))

    def write(self, name, value):
        path = self.box / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return path
