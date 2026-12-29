"""snapshot fetch：用假的 gh 核對收到的命令、結果與手動匯入相同、失敗時舊快照不變。"""

import json
import os
import shlex
import signal
import subprocess
import sys
import time

from flow import FETCHED, Flow
from helper import GIT, NOW, SKILL
from test_delivery import ReadyPR

# 每次呼叫把 argv 與開始時間記進 LOG，照 PLAN 的第一個相符項回應；PLAN 的鍵是 argv 的片段。
FAKE = f"#!{sys.executable}\n" + '''
import json, os, subprocess, sys, time
argv = sys.argv[1:]
at = time.time()
with open(os.environ["LOG"], "a") as f:
    f.write(json.dumps({"argv": argv, "at": at, "pid": os.getpid(), "tty": sys.stdin.isatty(),
                        "debug": os.environ.get("GH_DEBUG"), "prompt": os.environ.get("GH_PROMPT_DISABLED")}) + "\\n")
plan = json.load(open(os.environ["PLAN"]))
reply = next((r for k, r in plan if k in " ".join(argv)), None)
if reply is None:
    sys.exit("沒有預期這個命令")
if reply.get("child"):  # 占著輸出的子程序
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    open(os.environ["LOG"] + ".child", "w").write(str(child.pid))
time.sleep(reply.get("sleep", 0))
sys.stderr.write(reply.get("err", "").replace("$GH_TOKEN", os.environ.get("GH_TOKEN", "")))
sys.stdout.write(reply["out"] if isinstance(reply.get("out"), str) else json.dumps(reply.get("out")))
sys.exit(reply.get("exit", 0))
'''


def alive(pid):
    """還在跑；已結束、只差沒被收走的不算。"""
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


class Base(Flow):
    CONFIG = {"governance_issue": 1, "project_number": 7, "integration_branches": ["develop"]}
    TOKEN = "ghp_" + "a1B2" * 9

    def setUp(self):
        super().setUp()
        self.fake = self.write("bin/gh", FAKE)
        self.fake.chmod(0o755)
        self.log = self.box / "gh.log"
        five = self.issue(5, comments=[self.comment(5, "回報：x")])
        self.replies = {
            "issue list": {"out": [five, self.issue(6)]},
            "pr list --repo o/app --state open": {"out": [self.pr(9, "task/5-fix", "a" * 40)]},
            "pr list --repo o/app --state merged": {"out": []},
            "--branch master": {"out": self.gh["runs"]},
            "--branch develop": {"out": [self.run_row(2, "b" * 40, branch="develop")]},
            "project item-list": {"out": {"items": [{"id": "x"}], "totalCount": 1}},
            "issue view": {"out": self.threads[0]},
        }

    def fenv(self, **env):
        return {"DEVFLOW_TOOL_GH": str(self.fake), "LOG": str(self.log), "GH_TOKEN": self.TOKEN,
                "PLAN": str(self.write("plan.json", list(self.replies.items()))), **env}

    def fetch(self, *args, code=0, now=NOW, **env):
        self.log.unlink(missing_ok=True)
        return self.cli("snapshot", "fetch", *args, code=code, now=now, env=self.fenv(**env))

    def calls(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()]

    @property
    def file(self):
        return self.logs / "snapshot.json"

    def refused(self, *reasons, args=(), **env):
        """前後都有一份舊快照：exit 2、印原因、舊的位元組不變。"""
        self.snap()
        before = self.file.read_bytes()
        out = self.fetch(*args, code=2, **env)
        for reason in (*reasons, "快照沒有更新", "snapshot import"):
            self.assertIn(reason, self.err)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual([x.name for x in self.logs.iterdir() if x.name.endswith(".tmp")], [])
        self.assertNotIn("快照 2", out)


class Fetch(Base):
    def test_the_result_is_the_same_as_importing_the_same_output(self):
        out = self.fetch()
        fetched = self.file.read_bytes()
        flags = ("--issues", "--prs", "--merged", "--runs", "--runs", "--board", "--thread")
        args = []
        for i, (flag, reply) in enumerate(zip(flags, self.replies.values())):
            args += [flag, self.write(f"m{i}.json", reply["out"])]
        self.assertEqual(self.cli("snapshot", "import", *args, "--fetched-at", NOW), out)
        self.assertEqual(self.file.read_bytes(), fetched)
        self.assertNotIn("未查完", out)
        self.assertIn("runs 2、board 1、單張 1", out)

    def test_only_the_listed_read_only_commands_reach_gh(self):
        listed = [x[1:] for x in map(shlex.split, self.cli("snapshot", "commands").splitlines())]
        self.fetch(GH_DEBUG="api")
        calls = self.calls()
        self.assertCountEqual([c["argv"] for c in calls], listed)
        for c in calls:
            self.assertIn(c["argv"][:2], (["issue", "list"], ["issue", "view"], ["pr", "list"], ["run", "list"], ["project", "item-list"]))
            self.assertEqual((c["tty"], c["debug"], c["prompt"]), (False, None, "1"))

    def test_arguments_do_not_go_through_a_shell(self):
        f = self.root / ".devflow" / "workflow.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        name = f"CI; touch {self.box / 'pwned'} $(touch {self.box / 'pwned'})"
        data["review"]["base_ci_workflow"] = name
        f.write_text(json.dumps(data), encoding="utf-8")
        self.fetch()
        self.assertEqual(sum(name in c["argv"] for c in self.calls()), 2)
        self.assertFalse((self.box / "pwned").exists())

    def test_the_token_is_neither_printed_nor_stored(self):
        out = self.fetch()
        self.assertNotIn(self.TOKEN, out + self.err)
        self.replies["issue list"] = {"exit": 1, "err": "HTTP 401: $GH_TOKEN 無效"}
        self.refused("HTTP 401")
        self.assertNotIn(self.TOKEN, self.err)
        for secret in ("ghs_123_eyJh-b.eyJp_c.s1G-n", "github_pat_11AB_c-d.eTail", "0123456789abcdef" * 2 + "01234567", "dGVz.dC1-0"):
            for shown in (f"Authorization: Bearer {secret}", f"authorization: token {secret}", f"bearer {secret}", f"https://user:{secret}@github.com/o/app",
                          *([secret] if secret[:2] != "dG" else [])):
                self.replies["issue list"] = {"exit": 1, "err": f"壞了 {shown} 結尾"}
                self.fetch(code=2)
                self.assertRegex(self.err, "壞了 .*<遮蔽>.* 結尾")
                for part in (secret, *secret.split(".")[1:]):
                    self.assertNotIn(part, self.err, shown)
        for f in self.home.rglob("*"):
            if f.is_file():
                self.assertNotIn(self.TOKEN.encode(), f.read_bytes(), f)

    def test_any_failed_query_leaves_the_old_snapshot(self):
        for key in self.replies:
            with self.subTest(key):
                good = self.replies[key]
                self.replies[key] = {"exit": 1, "err": "HTTP 502: Bad Gateway", "out": []}
                self.refused("HTTP 502", " ".join(key.split()[:2]) if key[0] != "-" else "gh run list")
                self.replies[key] = good

    def test_not_logged_in(self):
        for key in self.replies:
            self.replies[key] = {"exit": 4, "err": "To get started with GitHub CLI, please run:  gh auth login", "out": ""}
        self.refused("exit 4", "gh auth login")
        self.assertEqual(self.err.count("gh auth login"), 1)
        self.assertNotIn("git fetch", self.err)

    def test_no_gh(self):
        self.snap()
        before = self.file.read_bytes()
        bin_ = self.box / "only-git"
        bin_.mkdir()
        (bin_ / "git").symlink_to(GIT)
        self.cli("snapshot", "fetch", code=2, env={"PATH": str(bin_)})
        self.assertIn("找不到 gh", self.err)
        self.assertEqual(self.file.read_bytes(), before)

    def test_output_that_is_not_the_expected_json(self):
        for out, reason in (("", "不是有效的 JSON"), ("<html>", "不是有效的 JSON"), ('[{"number": 1', "不是有效的 JSON"),
                            ({"message": "x"}, "陣列"), ([{"title": "x"}], "沒有 number")):
            with self.subTest(out):
                self.replies["issue list"] = {"out": out}
                self.refused(reason)

    def test_a_timeout_ends_every_query_and_its_children(self):
        self.replies["pr list --repo o/app --state merged"] = {"sleep": 60, "child": True, "out": []}
        began = time.monotonic()
        self.refused("超過 5 秒", "merged（gh pr list）", args=("--timeout", 5))
        self.assertLess(time.monotonic() - began, 30)
        self.assert_all_stopped()

    def assert_all_stopped(self):
        pids = [c["pid"] for c in self.calls()] + [int((self.box / "gh.log.child").read_text())]
        end = time.monotonic() + 5
        while any(map(alive, pids)) and time.monotonic() < end:
            time.sleep(0.1)
        self.assertEqual([x for x in pids if alive(x)], [])

    def test_a_failure_does_not_wait_for_the_slow_queries(self):
        self.replies["issue list"] = {"sleep": 2, "exit": 1, "err": "壞了"}
        self.replies["issue view"] = {"sleep": 60, "child": True, "out": {}}
        began = time.monotonic()
        self.refused("壞了")
        self.assertLess(time.monotonic() - began, 30)
        self.assert_all_stopped()

    def start(self, *args, before=(), **env):
        proc = subprocess.Popen([*before, sys.executable, "-B", str(self.script), *args, "snapshot", "fetch"], cwd=self.root,
                                env={**self.env, **self.fenv(**env)}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        return proc

    def wait_for(self, ready):
        end = time.monotonic() + 20
        while not ready() and time.monotonic() < end:
            time.sleep(0.05)
        self.assertTrue(ready())

    def test_being_terminated_also_ends_the_queries(self):
        self.replies["issue view"] = {"sleep": 60, "child": True, "out": {}}
        child = self.box / "gh.log.child"
        for number in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(number):
                child.unlink(missing_ok=True)
                proc = self.start()
                self.wait_for(lambda: child.exists() and child.read_text())
                proc.send_signal(number)
                self.assertEqual(proc.wait(20), 128 + number)
                self.assert_all_stopped()
                self.assertFalse(self.file.exists())

    # 收子程序的時候又收到訊號：每次 killpg 之前先對自己送一次
    AGAIN = ("import os, signal, sys; sys.path.insert(0, sys.argv[1]); from devflow import cli; real = os.killpg\n"
             "def again(*a):\n    os.kill(os.getpid(), signal.SIGTERM)\n    real(*a)\n"
             "os.killpg = again; sys.exit(cli.main(['snapshot', 'fetch']))")

    def test_another_signal_while_ending_the_queries_leaves_none(self):
        child = self.box / "gh.log.child"
        for reply in self.replies.values():
            reply["sleep"] = 60
        self.replies["issue view"]["child"] = True
        for name, broken in (("中止時", False), ("查詢失敗時", True)):
            with self.subTest(name):
                child.unlink(missing_ok=True)
                self.log.unlink(missing_ok=True)
                self.replies["issue list"] = {"sleep": 3 if broken else 60, "exit": 1, "err": "壞了"}
                proc = subprocess.Popen([sys.executable, "-B", "-c", self.AGAIN, str(SKILL / "scripts")], cwd=self.root, env={**self.env, **self.fenv()},
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.addCleanup(proc.wait)
                self.addCleanup(proc.kill)
                self.wait_for(lambda: child.exists() and child.read_text() and len(self.calls()) == len(self.replies))
                if not broken:
                    proc.send_signal(signal.SIGTERM)
                self.assertEqual(proc.wait(20), 128 + signal.SIGTERM)
                self.assert_all_stopped()

    def test_a_lock_left_by_a_killed_fetch_says_it_heals_itself(self):
        self.snap()
        before = self.file.read_bytes()
        lock = self.logs / ".snapshot.lock"
        lock.touch()
        self.fetch(code=2)
        for words in ("60 秒後自動收回", "稍後再跑一次", "快照沒有更新"):
            self.assertIn(words, self.err)
        self.assertEqual(self.file.read_bytes(), before)
        os.utime(lock, (time.time() - 61,) * 2)
        self.fetch()
        self.assertNotEqual(self.file.read_bytes(), before)
        self.assertFalse(lock.exists())

    def test_nohup_still_ignores_a_hangup(self):
        self.replies["issue view"]["sleep"] = 2
        proc = self.start(before=["nohup"])
        self.wait_for(lambda: self.log.exists() and len(self.calls()) == len(self.replies))
        proc.send_signal(signal.SIGHUP)
        self.assertEqual(proc.wait(20), 0)

    def test_an_older_fetch_does_not_replace_a_newer_snapshot(self):
        """先開始的那次最後才結束：留下後開始的那次的結果。"""
        for reply in self.replies.values():
            reply["sleep"] = 6
        slow = self.start(PLAN=str(self.write("slow.json", list(self.replies.items()))))
        self.wait_for(lambda: self.log.exists() and self.calls())
        time.sleep(1.1)  # 取得時間只到秒
        self.replies = {k: {**v, "sleep": 0} for k, v in self.replies.items()}
        self.replies["issue list"]["out"] = []
        fast = self.start()
        self.assertEqual(fast.wait(20), 0)
        self.assertIsNone(slow.poll())
        kept = self.file.read_bytes()
        self.assertEqual(slow.wait(30), 0)
        self.assertIn("現有的快照較新", slow.stdout.read())
        self.assertEqual(self.file.read_bytes(), kept)
        self.assertEqual(json.loads(kept)["issues"], [])

    def test_an_unusable_snapshot_does_not_block_the_next_fetch(self):
        self.fetch()
        good = self.file.read_bytes()
        self.snap(now="2026-12-28T12:00:00+08:00", fetched="2026-12-28T04:00:00Z")  # 對 NOW 來說在未來
        for bad in (self.file.read_bytes(), b"{", b"[]", b"{}"):
            self.file.write_bytes(bad)
            self.fetch()
            self.assertEqual(self.file.read_bytes(), good)

    def test_an_import_may_still_go_back_in_time(self):
        self.fetch()
        self.snap()
        self.assertEqual(json.loads(self.file.read_text(encoding="utf-8"))["fetched_at"], FETCHED)

    def test_a_failed_write_says_so_and_keeps_the_old_snapshot(self):
        self.snap()
        before = self.file.read_bytes()
        for key in ("issue list", "pr list --repo o/app --state open"):  # 各自放得下，合起來超過上限
            self.replies[key]["out"][0]["body"] = "x" * 40000
        limit = "import os, resource, sys; resource.setrlimit(resource.RLIMIT_FSIZE, (60000, 60000)); os.execv(sys.argv[1], sys.argv[1:])"
        proc = self.start("--now", NOW, before=[sys.executable, "-c", limit])
        out = proc.communicate(timeout=30)[0]
        self.assertEqual(proc.returncode, 2, out)
        self.assertIn("快照沒有更新", out)
        self.assertNotIn("Traceback", out)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual([x.name for x in self.logs.iterdir() if x.name.endswith((".tmp", ".lock"))], [])

    def test_a_timeout_must_be_a_positive_number(self):
        for bad in ("0", "-1", "nan", "inf", "x"):
            self.fetch(f"--timeout={bad}", code=64)
            self.assertFalse(self.log.exists())

    def test_the_time_is_when_the_first_query_started(self):
        for reply in self.replies.values():
            reply["sleep"] = 2
        began = time.time()
        done = subprocess.run([sys.executable, "-B", str(self.script), "snapshot", "fetch"], cwd=self.root,
                              env={**self.env, **self.fenv()}, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        from devflow.util import epoch
        at = epoch(json.loads(self.file.read_text(encoding="utf-8"))["fetched_at"])
        first = min(c["at"] for c in self.calls())
        self.assertLessEqual(int(began), at)
        self.assertLessEqual(at, first)

    def test_a_full_page_is_still_incomplete(self):
        self.replies["issue list"] = {"out": [self.issue(n) for n in range(2, 202)]}
        self.replies["project item-list"] = {"out": {"items": [], "totalCount": 300}}
        out = self.fetch()
        self.assertIn("issues 200（未查完）", out)
        self.assertIn("board 0（未查完）", out)
        self.assertIn("未查完", self.cli("questions", code=1))


class NoWorkflows(Base):
    """主線還沒有任何 workflow 檔時，gh run list 會失敗。"""
    CONFIG = {"governance_issue": 0, "integration_branches": ["develop"]}
    NONE = {"exit": 1, "err": "could not find any workflows named CI", "out": ""}

    def setUp(self):
        super().setUp()
        self.replies = {k: v for k, v in self.replies.items() if k.split()[0] in ("issue", "pr", "--branch") and k != "issue view"}
        self.git("push", "-q", "origin", "master:develop")
        self.git("fetch", "-q", "origin")

    def add_workflow(self, branch):
        self.git("checkout", "-q", "-B", "work", f"origin/{branch}")
        self.commit(".github/workflows/ci.yml", "name: X\n")
        self.git("push", "-q", "origin", f"work:{branch}")
        self.git("checkout", "-q", "master")
        self.git("fetch", "-q", "origin")

    def runs(self):
        doc = json.loads(self.file.read_text(encoding="utf-8"))
        return [r["databaseId"] for r in doc["runs"]], doc["complete"]["runs"]

    def test_a_base_without_workflows_has_no_ci(self):
        self.replies["--branch master"] = self.replies["--branch develop"] = self.NONE
        out = self.fetch()
        for branch in ("master", "develop"):
            self.assertIn(f"{branch} 還沒有 workflow 檔，沒有 CI 可查", out)
        self.assertIn("runs 0（未查完）", out)
        self.assertEqual(sum(c["argv"][:2] == ["run", "list"] for c in self.calls()), 2)
        fetched = self.file.read_bytes()
        args = []
        for flag, reply in zip(("--issues", "--prs", "--merged"), self.replies.values()):
            args += [flag, self.write(f"{flag}.json", reply["out"])]
        self.cli("snapshot", "import", *args, "--fetched-at", NOW)
        self.assertEqual(self.file.read_bytes(), fetched)

    def test_one_branch_does_not_answer_for_another(self):
        good = dict(self.replies)
        for none, other, kept in (("master", "develop", 2), ("develop", "master", 1)):
            with self.subTest(none):
                self.replies = {**good, f"--branch {none}": self.NONE}
                out = self.fetch()
                self.assertIn(f"{none} 還沒有 workflow 檔", out)
                self.assertNotIn(f"{other} 還沒有 workflow 檔", out)
                self.assertEqual(self.runs(), ([kept], False))
                self.replies[f"--branch {other}"] = {"exit": 1, "err": "HTTP 502", "out": ""}
                self.refused("HTTP 502")
        self.add_workflow("develop")
        self.replies = {**good, "--branch master": self.NONE, "--branch develop": self.NONE}
        self.refused("could not find any workflows")

    def test_only_that_message_from_a_surely_empty_base_is_excused(self):
        self.replies["--branch master"] = {"exit": 1, "err": "HTTP 502", "out": ""}
        self.refused("HTTP 502")
        self.assertNotIn("git fetch", self.err)
        self.replies["issue list"], good = self.NONE, self.replies["issue list"]
        self.replies["--branch master"] = self.NONE
        self.refused("issues（gh issue list）")
        self.replies["issue list"] = good
        os.utime(self.root / ".git" / "FETCH_HEAD", (time.time() - 7200,) * 2)
        self.refused("could not find any workflows", "完整的 git fetch")
        self.add_workflow("master")
        self.refused("could not find any workflows")


class RemoteCI(Base, ReadyPR):
    CONFIG = {"governance_issue": 0}

    def test_a_red_base_unknown_to_the_local_clone_still_blocks_the_merge(self):
        """本機剛 fetch 的主線沒有 workflow 檔，但 GitHub 上已經有紅的 run。"""
        self.git("fetch", "-q", "origin")
        red = [self.run_row(3, "c" * 40, "failure")]
        self.replies = {"issue list": {"out": []}, "pr list --repo o/app --state open": {"out": [self.one]},
                        "pr list --repo o/app --state merged": {"out": []}, "run list": {"out": red}}
        self.fetch()
        fetched = self.file.read_bytes()
        self.cli("merge-check", 9, code=1)
        self.assertIn("master 的 CI 是紅的", self.err)
        args = []
        for flag, reply in zip(("--issues", "--prs", "--merged", "--runs"), self.replies.values()):
            args += [flag, self.write(f"{flag}.json", reply["out"])]
        self.cli("snapshot", "import", *args, "--fetched-at", NOW)
        self.assertEqual(self.file.read_bytes(), fetched)
        self.cli("merge-check", 9, code=1)
        self.replies["run list"] = {"out": [self.run_row(3, "c" * 40)]}
        self.fetch()
        self.cli("merge-check", 9)  # 紅的 run 是唯一擋下的原因


class Manual(Flow):
    def test_the_manual_says_which_command_goes_online(self):
        self.assertIn("只有snapshotfetch與eventsrun會連網", "".join(self.cli("--help").split()))  # argparse 會折行
        skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("只有 `D snapshot fetch` 與 `D events run` 會連網", skill)
        self.assertIn("工具不會自己啟動排程", skill)
        self.assertNotIn("工具不連網", skill)
        part = (SKILL / "references" / "setup.md").read_text(encoding="utf-8").split("## 更新 GitHub 快照\n")[1].split("\n## ")[0]
        online = {r.split("|")[1].strip(): r.split("|")[2].strip() for r in part.splitlines() if r.startswith("| `D ")}
        self.assertEqual(online, {"`D snapshot fetch`": "會", "`D events run`": "會", "`D snapshot commands`": "不會", "`D snapshot import …`": "不會"})
        self.assertIn("沒有網路時", part)
        coordinator = (SKILL / "references" / "coordinator.md").read_text(encoding="utf-8").split("## 每一輪\n")[1].split("\n## ")[0]
        readme = (SKILL.parents[2] / "README.md").read_text(encoding="utf-8").split("## 哪個命令會連網\n")[1].split("\n## ")[0]
        for text in (coordinator, readme):
            for words in ("`D snapshot fetch`", "`D events run`", "其他.*命令都離線", "沒有網路時", "#更新-github-快照"):
                self.assertRegex(text, words)

    def test_no_other_module_runs_gh(self):
        for f in (SKILL / "scripts").rglob("*.py"):
            text = f.read_text(encoding="utf-8")
            if f.name != "snapshot.py":
                self.assertNotRegex(text, r"""tool\(["']gh["']|urllib|http\.client|import socket""", f.name)
