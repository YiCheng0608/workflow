"""寫入權限預檢、寫不進去時的訊息、獨立審查 session、沒有 Orca 時印的做法。"""

import json
import os
import shlex
import unittest

from flow import Flow, body


@unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root 不受權限位元限制")
class ReadOnly(Flow):
    def lock(self, folder):
        folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        return folder

    def ready(self):
        self.gh["issues"] = [self.issue(5)]
        self.snap()

    def test_preflight_names_each_place_and_leaves_nothing_behind(self):
        before = sorted(self.box.rglob("*"))
        out = self.cli("preflight")
        self.assertNotIn("寫不進去：", out)
        self.assertEqual(sorted(self.box.rglob("*")), before)
        self.lock(self.root / ".git")
        out = self.cli("preflight", code=2)
        self.assertIn(f"寫不進去：{self.root / '.git'}（", out)
        self.assertIn(f"可寫：{self.home}（", out)

    def test_doctor_says_so(self):
        self.lock(self.root / ".git")
        self.assertIn("preflight", " ".join(self.js("doctor", code=2)["problems"]))

    def test_dispatch_is_refused_before_anything_is_made(self):
        self.ready()
        self.lock(self.root / ".git")
        for more in (["--check"], []):
            self.dispatch(5, "fix", *more, code=1)
            self.assertIn("寫不進去", self.err)
        self.assertFalse(self.tree().exists())
        self.assertFalse((self.logs / "dispatch" / "5.json").exists())

    def test_an_unwritable_data_folder_is_a_message_not_a_traceback(self):
        folder = self.box / "唯讀"
        folder.mkdir()
        self.lock(folder)
        self.cli("coordinator", "start", "--terminal", "t", env={"DEVFLOW_DATA_DIR": str(folder / "x")}, code=2)
        self.assertNotIn("Traceback", self.err)
        for text in (str(folder / "x"), "preflight", "DEVFLOW_DATA_DIR"):
            self.assertIn(text, self.err)

    def test_a_missing_file_is_not_called_a_permission_problem(self):
        self.cli("comment", 5, "--role", "engineer", "--body-file", self.box / "沒有.md", code=2)
        self.assertNotIn("preflight", self.err)


class Codex(Flow):
    CONFIG = {"dispatch": {"provider": "codex"}}

    def command(self, *args, **kw):
        out = self.cli("preflight", *args, **kw)
        words = shlex.split(next(l for l in out.splitlines() if l.startswith("codex exec")))
        self.assertEqual(words[:6], ["codex", "exec", "-s", "workspace-write", "-c", "approval_policy=never"])
        return out, [b for a, b in zip(words, words[1:]) if a == "--add-dir"]

    def test_the_home_folder_is_never_offered(self):
        out, dirs = self.command()
        self.assertNotIn(str(self.home), dirs)
        self.assertIn(f"不要開放 {self.home}", out)
        self.assertEqual(dirs, [str(self.root / ".git"), str(self.home / "app-data"), str(self.tree().parent)])
        self.assertNotIn("danger", out)

    def test_an_engineer_gets_only_the_worktree_and_its_own_folder(self):
        self.gh["issues"] = [self.issue(5)]
        self.snap()
        self.assertIn("preflight --role engineer --issue 5", self.dispatch())
        _, dirs = self.command("--role", "engineer", "--issue", 5, cwd=self.tree())
        git = self.root / ".git"
        self.assertEqual(dirs, [str(git), str(git / "worktrees" / "task-5-fix"), str(self.home / "t5")])
        self.cli("preflight", "--issue", 0, code=64)

    def test_a_dedicated_task_folder_is_offered(self):
        _, dirs = self.command(env={"DEVFLOW_TASK_DIR": str(self.box / "暫存")})
        self.assertIn(str(self.box / "暫存"), dirs)

    def test_no_network_is_said(self):
        self.assertIn("沙箱沒有網路", self.command(env={"CODEX_SANDBOX_NETWORK_DISABLED": "1"})[0])
        self.assertNotIn("沙箱沒有網路", self.command()[0])


class Reviewer(Flow):
    def turn(self, event, role=None, **more):
        code = more.pop("code", 0)
        doc = {"session_id": "rev-1", "cwd": str(self.tree()), "hook_event_name": event, **more}
        return self.cli("hook", stdin=json.dumps(doc), env={"DEVFLOW_ROLE": role} if role else {}, code=code)

    def setUp(self):
        super().setUp()
        self.gh["issues"] = [self.issue(5)]
        self.snap()
        self.dispatch()

    def test_a_reviewer_is_not_an_engineer(self):
        for event in ("UserPromptSubmit", "Stop", "SessionEnd"):
            self.assertEqual(self.turn(event, "reviewer"), "")
        self.assertFalse((self.logs / "sessions" / "rev-1.json").exists())
        self.assertIn('"block"', self.turn("Stop", "其他"))
        self.assertTrue((self.logs / "sessions" / "rev-1.json").exists())

    def test_a_reviewer_is_still_guarded(self):
        self.turn("PreToolUse", "reviewer", tool_name="Bash", tool_input={"command": "cat .env"}, code=2)
        self.assertIn("擋下", self.err)

    def test_the_launch_command_carries_the_role(self):
        task = self.write("t6-review/task.md", "# 審查 PR #6\n")
        out = self.cli("review-launch", 6, "--task-file", task, "--worktree", self.tree())
        self.assertIn("DEVFLOW_ROLE=reviewer", out)
        self.assertIn("COMPOSE_PROJECT_NAME=t6-review", out)
        self.assertIn(f"請讀取審查任務檔 {task}", out)
        self.assertIn("不留言", out)
        self.assertNotIn("開工留言", out)
        self.assertNotIn("orca", out)
        self.cli("review-launch", 6, "--task-file", self.box / "沒有.md", code=1)
        self.cli("review-launch", 6, "--task-file", task, "--worktree", self.box, code=1)

    def test_a_closed_task_raises_no_session_event(self):
        self.cli("events", "session", "--issue", 5, "--state", "ended", "--session", "eng-1")
        closed = self.logs / "closed" / "5.json"
        closed.parent.mkdir(exist_ok=True)
        kinds = lambda: [e["kind"] for e in self.lines("events.jsonl")]  # noqa: E731
        closed.write_text(json.dumps({"issue": 5, "error": ""}), encoding="utf-8")
        self.git("worktree", "remove", str(self.tree()))
        self.cli("events", "poll")
        self.assertNotIn("engineer_ended", kinds())
        closed.write_text(json.dumps({"issue": 5, "error": "刪到一半"}), encoding="utf-8")
        self.cli("events", "poll")
        self.assertIn("engineer_ended", kinds())

    def test_a_second_worktree_keeps_its_events(self):
        self.cli("events", "session", "--issue", 5, "--state", "failed", "--session", "eng-1")
        closed = self.logs / "closed" / "5.json"
        closed.parent.mkdir(exist_ok=True)
        closed.write_text(json.dumps({"issue": 5, "error": ""}), encoding="utf-8")
        self.cli("events", "poll")
        self.assertIn("engineer_failed", [e["kind"] for e in self.lines("events.jsonl")])


class Backends(Flow):
    URL = "https://github.com/o/app/issues/5#issuecomment-9"

    def use(self, backend):
        f = self.root / ".devflow" / "workflow.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        data["dispatch"]["backend"] = backend
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def each(self):
        """每個會印 terminal 做法的命令，各自的輸出。"""
        self.gh["issues"] = [self.issue(5, comments=[self.comment(5, "提問：?")])]
        self.snap()
        screen = self.write("s.json", self.SCREEN)
        out = {"poll": self.cli("events", "poll"),
               "notify": self.cli("notify", "--url", self.URL, "--terminal", "term_x", "--screen-file", screen)}
        (self.logs / "dispatch").mkdir(exist_ok=True)
        (self.logs / "dispatch" / "5.json").write_text("{}", encoding="utf-8")
        out["send"] = self.cli("dispatch-send", 5, "--task-file", self.task_file(), "--terminal", "term_x", "--screen-file", screen)
        out["handoff"] = self.cli("coordinator", "handoff")
        out["take-over"] = self.cli("coordinator", "take-over", "coord-1", "--terminal", "term_b", env={"DEVFLOW_SESSION": "coord-2"})
        return out

    def test_without_orca_no_orca_command_is_printed(self):
        for name, text in self.each().items():
            with self.subTest(name):
                self.assertNotIn("orca", text)
                self.assertRegex(text, "term_a|term_x|開新的 terminal")

    def test_with_orca_the_commands_stay(self):
        self.use("orca")
        out = self.each()
        for name, text in out.items():
            with self.subTest(name):
                self.assertIn("orca terminal ", text)
        self.assertIn("--wait-submit 30", out["send"])

    def test_the_screen_is_required_only_with_orca(self):
        base = ("notify", "--url", self.URL, "--terminal", "term_x")
        self.assertIn("沒有確認框，再貼上", self.cli(*base))
        self.cli(*base, "--screen-file", self.write("s.json", self.PROMPT), code=1)
        self.use("orca")
        self.cli(*base, code=64)
        self.assertIn("--screen-file", self.err)


class SmallThings(Flow):
    def check(self, scope):
        text = body().replace("包含：a\n不做：無\n", scope)
        return self.cli("issue-check", "--body-file", self.write("i.md", text))

    def test_a_list_below_the_label_counts(self):
        for scope in ("包含：\n- a\n- b\n\n不做：\n\n1. c\n", "- 包含：\n  - a\n- 不做：無\n"):
            with self.subTest(scope):
                self.assertNotIn("沒有填", self.check(scope))

    def test_an_empty_label_is_still_noticed(self):
        for scope in ("包含：\n不做：無\n", "- 包含：\n- 不做：無\n", "包含：\n- \n不做：無\n", "包含：\n\n文字\n不做：無\n"):
            with self.subTest(scope):
                self.assertIn("「包含」沒有填", self.check(scope))

    def test_dependencies_stay_on_one_line(self):
        text = body().replace("資料：無", "資料：\n- #3 合併後")
        self.assertIn("「依賴的任務／資料」沒有填", self.cli("issue-check", "--body-file", self.write("i.md", text)))

    def test_the_board_is_only_mentioned_when_used(self):
        self.assertNotIn("board", self.snap())
        f = self.root / ".devflow" / "workflow.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "project_number": 3}), encoding="utf-8")
        self.assertIn("board 0（未查完）", self.snap())

    def test_a_small_risky_change_gets_one_answer(self):
        self.git("checkout", "-qb", "task/5-fix")
        self.commit("ops/x")
        out = self.cli("review-size")
        self.assertIn("獨立的審查代理", out)
        self.assertIn("ops/x", out)
        self.assertNotIn("行內審查", out)

    def test_pr_comments_live_with_the_issue(self):
        say = lambda *more, **kw: self.cli("comment", 6, "--where", "pr", "--role", "engineer", "--body-file", self.write("c.md", "回報：x"), *more, **kw)  # noqa: E731
        self.assertIn(f"{self.home}/t6/", say())
        self.gh["prs"] = [self.pr(6, "task/5-fix", self.git("rev-parse", "HEAD"))]
        self.snap()
        out = say()
        self.assertIn("gh pr comment 6 ", out)
        self.assertIn(f"{self.home}/t5/", out)

    def test_whoami(self):
        out = self.cli("whoami")
        for text in ("session coord-1", "branch master", self.git("rev-parse", "HEAD")):
            self.assertIn(text, out)
        self.cli("whoami", env={"DEVFLOW_SESSION": ""}, code=64)
