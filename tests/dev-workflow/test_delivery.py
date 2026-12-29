"""分流、AC、派工與衝突、名額、PR、合併關卡、結案、防再犯。"""

import hashlib
import json
import os
import sys
import time
import unittest

from flow import AC3, Flow, body

PR_BODY = """Closes #5

## 怎麼驗證

- AC 逐條結果：
  - AC-1：`pytest test_1` 3 passed
  - AC-2：`pytest test_2` 1 passed
  - AC-3：https://example.com/run/1

## 欄位

- 會過期的記憶：{memory}
"""


class Intake(Flow):
    def test_triage_follows_the_configured_paths(self):
        self.assertIn("第 1 類", self.cli("triage", "ops/deploy.sh", "src/a.py"))
        self.assertIn("第 2 類", self.cli("triage", "src/a.py"))
        self.assertIn("小任務統籌可自做", self.cli("triage", "src/a.py"))
        out = self.cli("triage", "docs/x.md", "src/a.test.ts")
        self.assertIn("第 3 類", out)
        self.assertIn("仍要 PR 與 CI", out)

    def check(self, text, code):
        return self.cli("issue-check", "--body-file", self.write("i.md", text), code=code)

    def test_acceptance_must_finish_on_the_day(self):
        self.check(body(), 0)
        for wait in ("部署後一週沒有錯誤", "自然流量下正常", "滿 5 個交易日", "部署後下一個交易日讀回"):
            self.assertIn("當日驗不完", self.check(body(AC3.replace("跑測試 test_2", wait)), 5))
        reason = "滿 5 個交易日\n  等待理由：前瞻紀錄，每日一筆"
        self.check(body(AC3.replace("跑測試 test_2", reason)), 0)
        self.check(body(AC3.replace("跑測試 test_2", "滿 5 天\n  等待理由：<哪一種與說明>")), 5)
        self.check(body(AC3.replace("跑測試 test_2", "未滿 5 天的資料要列出")), 0)

    def test_what_stock_lab_leaves_to_people_is_only_a_reminder(self):
        for text, note in ((body("- [ ] AC-1：x"), "AC 要 3～5 條，現在 1 條"),
                           (body(AC3.replace("跑測試 test_2", "")), "AC-2 沒有內容"),
                           (body(AC3.replace("跑測試 test_2", "上線後 3 天沒有錯誤")), "AC-2（「上線後 3 天」） 可能當日驗不完"),
                           (body(AC3.replace("跑測試 test_2", "滿 5 個工作日")), "可能當日驗不完"),
                           (body(AC3.replace("AC-2：跑測試 test_2", "**AC-2**：自然流量")), "可能當日驗不完"),
                           (body(deps=""), "「依賴的任務"), (body().replace("## 目標", "## 其他"), "「目標」")):
            out = self.check(text, 0)
            self.assertIn("人工核對（不擋）：", out)
            self.assertIn(note, out)
            self.assertIn("Issue 可派工", out)
        self.assertNotIn("人工核對", self.check(body(), 0))


class StrictIntake(Flow):
    CONFIG = {"strict": True}

    def test_the_same_cases_are_refused(self):
        for text, code in ((body(deps=""), 1), (body().replace("## 目標", "## 其他"), 1), (body("- [ ] AC-1：x"), 1), (body(AC3.replace("跑測試 test_2", "")), 1),
                           (body(AC3.replace("跑測試 test_2", "上線後 3 天沒有錯誤")), 5),
                           (body(AC3.replace("跑測試 test_2", "滿 5 個工作日")), 5),
                           (body(AC3.replace("AC-2：跑測試 test_2", "**AC-2**：自然流量")), 5),
                           (body(AC3.replace("跑測試 test_2", "部署後一週")), 5), (body(), 0)):
            out = self.cli("issue-check", "--body-file", self.write("i.md", text), code=code)
            self.assertNotIn("人工核對", out)


class Dispatch(Flow):
    def setUp(self):
        super().setUp()
        self.gh["issues"] = [self.issue(5), self.issue(6)]
        self.snap()

    def test_a_task_gets_its_own_worktree_from_the_fetched_base(self):
        self.assertIn("可派工", self.dispatch(5, "fix", "--check"))
        self.assertFalse(self.tree().exists())
        out = self.dispatch()
        self.assertEqual(self.git("branch", "--show-current", cwd=self.tree()), "task/5-fix")
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.tree()), self.git("rev-parse", "origin/master"))
        self.assertIn("COMPOSE_PROJECT_NAME=task-5", out)
        self.assertIn("additionalDirectories", out)
        self.dispatch(code=1)
        self.assertIn("已有本地 branch task/5-fix", self.err)

    def fails(self, *notes, **kw):
        """嚴格模式拒絕而且什麼都沒建；預設列出同一批提醒並派工。"""
        def call(code):
            out = self.dispatch(code=code, **kw)
            self.assertEqual(self.tree().exists(), code == 0)
            return out
        return self.by_hand(call, *notes)

    def test_every_precondition_is_listed_at_once(self):
        self.gh["issues"] = [self.issue(5, title="[候選] x", text=body("- [ ] AC-1：x", deps="#6 合併後").replace("## 目標", "## 其他")), self.issue(6)]
        self.gh["runs"][0]["conclusion"] = "failure"
        self.snap()
        self.fails("不是 [任務] 開頭", "「目標」", "#6（本文）", "要寫「AC 共 1 條」", "CI 是紅的")

    def test_a_closed_issue_or_an_unknown_base_ci_is_a_reminder(self):
        self.commit(".github/workflows/ci.yml", "name: CI\n")
        self.git("push", "-q", "origin", "master")
        self.git("fetch", "-q", "origin")
        self.gh["issues"] = [self.issue(5, state="CLOSED")]
        self.gh["runs"] = []
        self.snap()
        self.fails("不是 open", "CI 未查完")

    def test_a_base_without_any_workflow_is_a_reminder(self):
        self.gh["issues"] = [self.issue(5)]
        self.gh["runs"] = []
        self.snap()
        self.fails("master 還沒有 CI workflow")

    def test_a_base_nobody_listed_is_a_reminder(self):
        self.git("push", "-q", "origin", "master:feat/big")
        self.git("fetch", "-q", "origin")
        self.by_hand(lambda c: self.dispatch(5, "fix", "--base", "feat/big", code=c), "不在 integration_branches")

    def test_real_blockers_stay_and_the_reminders_are_still_shown(self):
        self.gh["issues"] = [self.issue(5, title="[候選] x", text=body(AC3.replace("跑測試 test_2", "部署後一週沒有錯誤")))]
        self.snap()
        out = self.dispatch(code=1)
        self.assertIn("人工核對（不擋）：標題不是", out)
        self.assertNotIn("標題不是", self.err)
        self.assertIn("當日驗不完", self.err)
        self.assertEqual(self.git("branch", "--list", "task/*"), "")
        for text in ("", " \n"):
            self.cli("dispatch", 5, "fix", "--task-file", self.write("empty/task.md", text), code=1)
            self.assertIn("是空的", self.err)
        bad = self.write("a$b/task.md", self.task_file().read_text(encoding="utf-8"))
        self.cli("dispatch", 5, "fix", "--task-file", bad, code=1)
        self.assertIn("目錄名不能有", self.err)
        self.assertFalse(self.tree().exists())

    def test_a_second_worktree_of_the_same_issue_keeps_the_old_whitelist(self):
        self.dispatch(5, whitelist="`src/a.py`")
        self.by_hand(lambda c: self.dispatch(5, "again", whitelist="`src/b.py`", code=c), "#5 已有 worktree")
        self.by_hand(lambda c: self.dispatch(6, "other", whitelist="`src/a.py`", code=c), "檔案衝突：#5 也會改 src/a.py")

    def test_quiet_hours_are_a_reminder(self):
        f = self.root / ".devflow" / "workflow.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        data["environment"] = {**data.get("environment", {}), "dispatch_quiet_windows": [["09:00", "11:00"]]}
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.fails("09:00～11:00 不派新工")

    def test_reminders_are_shown_and_do_not_stop_it(self):
        self.gh["issues"] = [self.issue(5, text=body(AC3.replace("跑測試 test_2", "上線後 3 天沒有錯誤")))]
        self.snap()
        self.assertIn("人工核對（不擋）：Issue：AC-2", self.dispatch(5, "fix", "--check"))
        self.assertIn("人工核對（不擋）：Issue：AC-2", self.dispatch())

    def test_an_ac_that_waits_for_days_stops_it(self):
        self.gh["issues"] = [self.issue(5, text=body(AC3.replace("跑測試 test_2", "部署後一週沒有錯誤")))]
        self.snap()
        self.dispatch(code=1)
        self.assertIn("當日驗不完", self.err)
        self.assertFalse(self.tree().exists())

    def test_a_pending_run_after_a_red_one_is_still_red(self):
        sha = self.git("rev-parse", "HEAD")
        self.gh["runs"] = [self.run_row(1, sha, "failure"), {**self.run_row(2, sha), "status": "in_progress", "conclusion": ""}]
        self.snap()
        self.strict()
        self.dispatch(code=1)
        self.assertNotIn("CI 是紅的", self.dispatch(5, "fix", "--fixes-base-ci"))

    def test_overlapping_files_are_a_conflict(self):
        self.dispatch(5, whitelist="`src/`")
        self.by_hand(lambda c: self.dispatch(6, "other", "--check", whitelist="`src/a.py`", code=c), "檔案衝突：#5 也會改 src/a.py")
        self.strict()
        self.assertNotIn("檔案衝突", self.dispatch(6, "other", "--allow-overlap", "不同函式，6 先合併", whitelist="`src/a.py`"))

    def test_a_file_changed_outside_the_whitelist_also_conflicts(self):
        self.dispatch(5, whitelist="`src/b.py`")
        self.commit("lib/c.py", cwd=self.tree())
        self.by_hand(lambda c: self.dispatch(6, "other", whitelist="`lib/c.py`", code=c), "檔案衝突：#5 也會改 lib/c.py")

    def test_no_slot_is_a_reminder(self):
        self.gh["issues"] += [self.issue(n) for n in (11, 12, 13)]
        self.snap()
        for n in (11, 12, 13):
            self.git("worktree", "add", "-q", "-b", f"task/{n}-x", str(self.box / f"task-{n}-x"))
        self.fails("沒有名額：已用 3／3")

    def test_the_task_file_is_checked(self):
        f = self.task_file()
        f.write_text(f.read_text(encoding="utf-8").replace("單元測試", "<填驗法>"), encoding="utf-8")
        self.by_hand(lambda c: self.cli("dispatch", 5, "fix", "--task-file", f, code=c), "還有沒填的 <填驗法>")

    def test_a_task_file_inside_a_worktree_is_a_reminder(self):
        f = self.root / "task.md"
        f.write_text(self.task_file().read_text(encoding="utf-8"), encoding="utf-8")
        self.by_hand(lambda c: self.cli("dispatch", 5, "fix", "--check", "--task-file", f, code=c), "任務檔要放 worktree 外")

    def test_an_old_fetch_is_refused(self):
        import os
        head = self.root / ".git" / "FETCH_HEAD"
        os.utime(head, (1, 1))
        self.dispatch(code=1)
        self.assertIn("沒有 fetch", self.err)

    def test_the_prompt_is_checked_before_sending(self):
        self.dispatch()
        args = ("dispatch-send", 5, "--task-file", self.task_file(), "--terminal", "term_e", "--screen-file")
        self.cli(*args, self.write("s.json", self.PROMPT), code=1)
        self.assertIn("再貼上：請讀取任務檔", self.cli(*args, self.write("s.json", self.SCREEN)))

    def test_recover_lists_what_was_saved(self):
        self.dispatch()
        self.commit("src/a.py", message="做了一半", cwd=self.tree())
        (self.tree() / "src" / "b.py").write_text("x", encoding="utf-8")
        self.write("家 目錄/t5/out/result.txt", "x")
        out = self.cli("recover", 5)
        for text in ("做了一半", "未 commit", "result.txt", "不重派"):
            self.assertIn(text, out)

    def test_orca_backend(self):
        fake = self.write("bin/orca", f"#!{sys.executable}\n" + '''
import json, subprocess, sys, os
a = sys.argv[1:]
open(os.environ["LOG"], "a").write(json.dumps(a) + "\\n")
path = os.environ["TREE"]
subprocess.run(["git", "worktree", "add", "-q", "-b", "u/task-5-fix", path, a[a.index("--base-branch") + 1]], check=True)
print(json.dumps({"result": {"worktree": {"path": path, "branch": "refs/heads/u/task-5-fix"}}}))
''')
        fake.chmod(0o755)
        f = self.root / ".devflow" / "workflow.json"
        config = json.loads(f.read_text(encoding="utf-8"))
        config["dispatch"]["backend"] = "orca"
        f.write_text(json.dumps(config), encoding="utf-8")
        tree = self.box / "orca 工作區" / "task-5-fix"
        out = self.dispatch(env={"DEVFLOW_TOOL_ORCA": str(fake), "LOG": str(self.box / "log"), "TREE": str(tree)})
        self.assertIn("orca terminal create", out)
        self.assertIn("--no-parent", (self.box / "log").read_text())
        self.assertEqual(self.git("branch", "--show-current", cwd=tree), "task/5-fix")


class Slots(Flow):
    """只等合併、等外部（有期限）不占名額；判定不了的占。"""

    def setUp(self):
        super().setUp()
        self.gh["issues"] = [self.issue(5)]
        self.snap()
        self.dispatch()
        self.head = self.commit("src/a.py", cwd=self.tree())

    def used(self, text, reason):
        self.snap()
        out = self.cli("patrol", code=None)
        self.assertIn(f"名額：已用 {text}／3", out)
        self.assertIn(reason, out)

    def cli(self, *args, code=0, **kw):
        if code is None:
            for c in (0, 11):
                try:
                    return super().cli(*args, code=c, **kw)
                except AssertionError:
                    continue
        return super().cli(*args, code=code, **kw)

    def test_states(self):
        self.used(1, "開發中")
        ok = self.comment(9, f"review：可合併，必修 0 項（head `{self.head[:12]}`）。", mark=True)
        pr = self.pr(9, "task/5-fix", self.head)
        self.gh["prs"] = [pr]
        self.used(1, "review 中")
        pr["comments"] = [self.comment(9, f"review：必修 2 項，建議 0 項（head `{self.head[:12]}`）", mark=True)]
        self.used(1, "有必修 2 項")
        pr["comments"] = [ok]
        self.used(0, "只等合併")
        pr["statusCheckRollup"] = self.checks(required="FAILURE")
        self.used(1, "CI 紅")

    def test_waiting_outside_needs_a_deadline(self):
        def wait(text):
            self.gh["issues"] = [self.issue(5, comments=[self.comment(5, f"回報：等外部（head `{self.head[:12]}`）：{text}")])]
        wait("來源公布")
        self.used(1, "沒有 head 或期限")
        wait("來源公布，預計 2026-12-28 18:00（台北）")
        self.used(0, "期限 2026-12-28 18:00")
        wait("來源公布，預計 2026-12-28 09:00（台北）")
        self.used(1, "已過期限")

    def test_a_new_commit_ends_the_external_wait(self):
        self.gh["issues"] = [self.issue(5, comments=[self.comment(5, f"回報：等外部（head `{self.head[:12]}`）：x，預計 2026-12-28 18:00")])]
        self.commit("src/b.py", cwd=self.tree())
        self.used(1, "等外部宣告失效")


class PullRequest(Flow):
    def check(self, text, labels="", code=1):
        return self.cli("pr-check", "--base", "origin/master", "--body-file", self.write("pr.md", text), "--labels", labels, code=code)

    def test_rules(self):
        self.git("checkout", "-qb", "task/5-fix")
        self.commit("src/ui/a.ts", message="Fixes #5")
        out = self.check("<!-- Closes #5 -->\nSECRET-1")
        for rule in "abcefg":
            self.assertIn(f"- {rule}：", out)
        self.commit("ops/x.sh")
        self.assertIn("- d：", self.check(PR_BODY.format(memory="無")))
        self.assertIn("AC-3 沒有結果", self.check(PR_BODY.format(memory="無").replace("https://example.com/run/1", "")))
        self.assertIn("「會過期的記憶」是空的", self.check(PR_BODY.format(memory="<!-- 沒有寫無 -->")))

    HOLLOW = PR_BODY.format(memory="無").replace("https://example.com/run/1", "通過")

    def test_a_bare_pass_is_left_to_the_reviewer(self):
        self.git("checkout", "-qb", "task/5-fix")
        self.commit("src/a.py")
        out = self.check(self.HOLLOW, code=0)
        self.assertIn("人工核對（不擋）：AC-3 只寫「通過」不算", out)
        self.assertIn("PR 檢查通過", out)
        self.assertNotIn("人工核對", self.check(PR_BODY.format(memory="無"), code=0))

    def test_docs_need_no_issue(self):
        self.git("checkout", "-qb", "docs/x")
        self.commit("docs/a.md")
        self.check("改文件，驗證見 CI", code=0)

    def test_size_decides_who_reviews(self):
        self.git("checkout", "-qb", "task/5-fix")
        self.commit("src/a.py", "x\n" * 10)
        self.commit("pnpm-lock.yaml", "y\n" * 5000)
        self.assertIn("10 行", self.cli("review-size"))
        self.assertIn("行內審查", self.cli("review-size"))
        self.commit("src/a.py", "x\n" * 1500)
        self.assertIn("獨立的審查代理", self.cli("review-size"))
        self.assertIn("獨立的審查代理", self.cli("review-size", "--shots", 20))


class Board(Flow):
    """有看板的專案：pr-check 過了才提醒開 PR 後要設的欄位。"""
    CONFIG = {"project_number": 3}
    STEP = "開 PR 後把看板的 #5 設「待整合」"

    def setUp(self):
        super().setUp()
        self.git("checkout", "-qb", "task/5-fix")
        self.commit("src/a.py")

    def check(self, text=None, code=0, env=None):
        return self.cli("pr-check", "--base", "origin/master", "--body-file", self.write("pr.md", text or PR_BODY.format(memory="無")), code=code, env=env)

    def test_the_step_is_printed_once_the_check_passes(self):
        self.assertEqual(self.check().count(self.STEP), 1)
        self.assertNotIn("看板", self.check(PR_BODY.format(memory=""), code=1))

    def test_ci_does_not_print_it(self):
        self.assertNotIn("看板", self.check(env={"GITHUB_ACTIONS": "true"}))

    def test_only_the_issues_this_pr_closes_are_named(self):
        text = "<!-- Closes #9 -->\nCloses #5\n" + PR_BODY.format(memory="無")
        out = self.check(text)
        self.assertEqual(out.count("看板"), 1)
        self.assertIn(self.STEP, out)

    def test_the_name_comes_from_the_config(self):
        self.setting(text={"board_merging": "In review"})
        self.assertIn("看板的 #5 設「In review」", self.check())

    def test_without_a_board_there_is_no_step(self):
        self.setting(project_number=0)
        self.assertNotIn("看板", self.check())

    def setting(self, **more):
        f = self.root / ".devflow" / "workflow.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), **more}, ensure_ascii=False), encoding="utf-8")


class StrictPullRequest(Flow):
    CONFIG = {"strict": True}

    def test_a_bare_pass_is_refused(self):
        self.git("checkout", "-qb", "task/5-fix")
        self.commit("src/a.py")
        out = self.cli("pr-check", "--base", "origin/master", "--body-file", self.write("pr.md", PullRequest.HOLLOW), code=1)
        self.assertIn("- b：AC-3 只寫「通過」不算", out)
        self.assertNotIn("人工核對", out)


class ReadyPR(Flow):
    PATH = "src/a.py"

    def setUp(self):
        super().setUp()
        self.git("checkout", "-qb", "task/5-fix")
        self.head = self.commit(self.PATH)
        self.git("checkout", "-q", "master")
        self.one = self.pr(9, "task/5-fix", self.head, PR_BODY.format(memory="無"), [self.review(self.head)])
        self.gh["prs"] = [self.one]

    def review(self, head, more="", mark=True):
        return self.comment(9, f"review：可合併，必修 0 項（head `{head}`）。{more}", mark=mark, where="pull")

    def by(self, github, *args):
        old = dict(self.env)
        if github:
            self.env.update(GIT_COMMITTER_NAME="GitHub", GIT_COMMITTER_EMAIL="noreply@github.com")
        self.git(*args)
        self.env = old
        self.one["headRefOid"] = self.git("rev-parse", "HEAD")
        return self.one["headRefOid"]

    def update_branch(self, *, github=True, ref="origin/master", advance=True):
        """主線前進後併進 PR 分支；github=True 時 committer 和 GitHub 的 update-branch 一樣。"""
        if advance:
            self.git("checkout", "-q", "master")
            sha = self.commit("docs/base.md", f"{len(self.gh['runs'])}\n")
            self.git("push", "-q", "origin", "master")
            self.gh["runs"].append(self.run_row(len(self.gh["runs"]) + 1, sha))
        self.git("checkout", "-q", "task/5-fix")
        return self.by(github, "merge", "-q", "--no-ff", "-m", f"Merge {ref}", ref)

    def merge(self, code=0, *more):
        self.snap()
        return self.cli("merge-check", 9, *more, code=code)


class Merge(ReadyPR):
    def test_the_command_is_locked_to_the_reviewed_head(self):
        out = self.merge()
        self.assertIn(f"gh pr merge 9 --repo o/app --merge --match-head-commit {self.head}", out)
        self.assertEqual(self.lines("merge-evidence.jsonl")[0]["head"], self.head)

    def test_a_bare_pass_is_shown_to_the_coordinator(self):
        self.one["body"] = PullRequest.HOLLOW
        out = self.merge()
        self.assertIn("人工核對（不擋）：AC-3 只寫「通過」不算", out)
        self.assertIn("--match-head-commit", out)

    def test_a_review_of_an_older_head_does_not_count(self):
        self.git("checkout", "-q", "task/5-fix")
        self.one["headRefOid"] = self.commit("src/b.py")
        self.merge(1)
        self.assertIn("要重新審查", self.err)

    def test_ci_must_be_green_on_this_head(self):
        self.one["statusCheckRollup"] = self.checks(pr="FAILURE")
        self.merge(1)
        self.one["statusCheckRollup"] = self.checks()[:1]
        self.merge(1)
        self.assertIn("pr 沒有結果", self.err)

    def test_a_cancelled_rerun_does_not_hide_the_result(self):
        self.one["statusCheckRollup"] = self.checks() + [
            {**self.checks()[0], "conclusion": "CANCELLED", "detailsUrl": "https://github.com/o/app/actions/runs/99/job/1"}]
        self.merge()

    def test_only_the_coordinators_review_counts(self):
        self.one["comments"] = [self.review(self.head, mark=False)]
        self.merge(1)
        self.assertIn("沒有統籌的審查留言", self.err)

    def test_only_trusted_authors_can_approve(self):
        for by, code in (("OWNER", 0), ("MEMBER", 0), ("COLLABORATOR", 0), ("NONE", 1), ("CONTRIBUTOR", 1), ("FIRST_TIME_CONTRIBUTOR", 1), ("MANNEQUIN", 1)):
            with self.subTest(by):
                self.one["comments"][0]["authorAssociation"] = by
                self.merge(code)
                if code:
                    self.assertIn("沒有統籌的審查留言", self.err)

    def test_an_outsider_can_neither_approve_nor_block(self):
        outsider = lambda text: self.comment(9, text, mark=True, where="pull", by="NONE")  # noqa: E731
        self.one["comments"].append(outsider(f"review：必修 9 項（head `{self.head}`）"))
        self.merge()
        self.one["comments"] = [self.comment(9, f"review：必修 1 項（head `{self.head}`）", mark=True, where="pull"),
                                outsider(f"review：可合併，必修 0 項（head `{self.head}`）")]
        self.merge(1)
        self.assertIn("最新審查不是", self.err)

    def test_an_unknown_author_is_not_judged(self):
        for value in (None, "", 1):
            with self.subTest(value=value):
                self.one["comments"] = [self.review(self.head), self.comment(9, "回報：x", by=None)]
                if value is not None:
                    self.one["comments"][1]["authorAssociation"] = value
                self.merge(1)
                self.assertIn("看不出作者身分", self.err)
        self.one["comments"] = [self.comment(9, f"review：可合併，必修 0 項（head `{self.head}`）", mark=True, by=None)]
        self.merge(1)
        self.snap()  # 清單與單張都一樣
        self.threads.append(self.one)
        self.merge(1)
        self.assertIn("看不出作者身分", self.err)

    def test_red_base_blocks_all_but_its_fix(self):
        self.gh["runs"][0]["conclusion"] = "failure"
        self.merge(1)
        self.assertIn("先修主線", self.err)
        self.merge(0, "--fixes-base-ci")

    def test_the_pr_that_adds_the_first_ci_can_pass(self):
        self.gh["runs"] = []
        self.assertIn("人工核對（不擋）：master 還沒有 CI workflow", self.merge())
        self.one["statusCheckRollup"] = self.checks(required="FAILURE")
        self.merge(1)
        self.assertIn("required failure", self.err)

    def test_no_runs_on_a_base_with_a_workflow_is_unread(self):
        self.commit(".github/workflows/ci.yml", "name: CI\n")
        self.git("push", "-q", "origin", "master")
        self.git("fetch", "-q", "origin")
        self.update_branch(advance=False)
        self.git("checkout", "-q", "master")
        self.gh["runs"] = []
        self.merge(1)
        self.assertIn("master 的 CI 未查完", self.err)

    def test_an_old_fetch_does_not_prove_there_is_no_workflow(self):
        self.gh["runs"] = []
        old = time.time() - 2 * 3600
        os.utime(self.root / ".git" / "FETCH_HEAD", (old, old))
        self.merge(1)
        self.assertIn("master 的 CI 未查完", self.err)

    def test_fetching_only_the_pr_does_not_prove_there_is_no_workflow(self):
        self.gh["runs"] = []
        self.git("push", "-q", "origin", "task/5-fix")
        self.git("fetch", "-q", "origin", "task/5-fix")
        self.merge(1)
        self.assertIn("master 的 CI 未查完", self.err)

    def test_behind_is_refused(self):
        self.commit("README.md", "y\n")
        self.git("push", "-q", "origin", "master")
        self.gh["runs"].append(self.run_row(2, self.git("rev-parse", "HEAD")))
        self.merge(1)
        self.assertIn("沒跟上 master", self.err)
        self.assertIn(f"gh api -X PUT repos/o/app/pulls/9/update-branch -f expected_head_sha={self.head}", self.err)
        self.one["mergeStateStatus"] = "DIRTY"
        self.merge(1)
        self.assertIn("解完要重新審查", self.err)
        self.assertNotIn("update-branch", self.err)

    def test_a_truncated_comment_page_is_not_judged(self):
        self.one["comments"] = [self.comment(9, "回報：x") for _ in range(99)] + self.one["comments"]
        self.merge(1)
        self.assertIn("未查完：PR 留言", self.err)


class ReusedReview(ReadyPR):
    """stock-lab 的例外：審查後只有 update-branch 併入目標分支，沿用原審查；合併仍鎖目前的 HEAD。"""

    def refused(self, text="要重新審查"):
        self.merge(1)
        self.assertIn(text, self.err)
        self.assertEqual(self.lines("merge-evidence.jsonl"), [])

    def test_update_branch_keeps_the_review_and_locks_the_new_head(self):
        self.update_branch()
        new = self.update_branch()
        out = self.merge()
        self.assertIn(f"--match-head-commit {new}", out)
        self.assertIn(f"沿用 {self.head[:12]} 的審查", out)
        row = self.lines("merge-evidence.jsonl")[0]
        self.assertEqual((row["head"], row["reviewed_head"]), (new, self.head))

    def test_ci_must_be_green_again_on_the_new_head(self):
        self.update_branch()
        self.one["statusCheckRollup"] = self.checks(required="FAILURE")
        self.refused("CI 不是全綠")
        self.one["statusCheckRollup"] = []
        self.refused("CI 不是全綠")

    def test_a_commit_before_or_after_the_update_is_refused(self):
        self.update_branch()
        self.one["headRefOid"] = self.commit("src/b.py")
        self.refused()
        self.update_branch()
        self.refused()

    def test_a_merge_made_locally_is_refused(self):
        self.update_branch(github=False)
        self.refused()

    def test_a_forged_update_with_extra_content_is_refused(self):
        self.update_branch()
        (self.root / "src" / "evil.py").write_text("x\n", encoding="utf-8")
        self.git("add", "-A")
        self.by(True, "commit", "-q", "--amend", "--no-edit")  # committer 寫成 GitHub，內容多一個檔
        self.refused()

    def test_a_resolved_conflict_is_refused(self):
        self.git("checkout", "-q", "master")
        sha = self.commit(self.PATH, "主線也改\n")
        self.git("push", "-q", "origin", "master")
        self.gh["runs"].append(self.run_row(2, sha))
        self.git("checkout", "-q", "task/5-fix")
        self.by(True, "merge", "-q", "--no-ff", "-X", "ours", "-m", "Merge", "origin/master")
        self.refused()

    def test_a_merge_of_another_branch_is_refused(self):
        self.git("checkout", "-qb", "other", "origin/master")
        self.commit("src/c.py")
        self.update_branch(ref="other", advance=False)
        self.refused()

    def test_a_single_parent_commit_by_github_is_refused(self):
        self.git("checkout", "-q", "task/5-fix")
        self.by(True, "commit", "-q", "--allow-empty", "-m", "網頁上改")
        self.refused()

    def test_rewritten_history_is_refused(self):
        self.git("checkout", "-q", "task/5-fix")
        self.git("commit", "-q", "--amend", "-m", "改寫")
        self.update_branch()
        self.refused()

    def test_dropping_the_reviewed_commit_is_refused(self):
        self.git("checkout", "-q", "task/5-fix")
        self.one["comments"] = [self.review(self.commit("src/b.py"))]
        self.git("reset", "-q", "--hard", self.head)
        self.update_branch()
        self.refused()

    def test_a_later_review_with_findings_wins(self):
        new = self.update_branch()
        self.one["comments"].append(self.comment(9, f"review：必修 1 項，建議 0 項（head `{new}`）", mark=True, where="pull"))
        self.refused("最新審查不是")


class ReusedReviewOnIntegration(ReadyPR):
    CONFIG = {"integration_branches": ["feat/big"]}

    def test_the_update_must_come_from_the_target_branch(self):
        self.git("checkout", "-qb", "feat/big", "origin/master")
        sha = self.commit("docs/big.md")
        self.git("push", "-q", "origin", "feat/big")
        self.gh["runs"].append(self.run_row(2, sha, branch="feat/big"))
        new = self.update_branch(ref="origin/feat/big", advance=False)
        self.merge(1)  # 目標是 master，feat/big 的內容沒審過
        self.assertIn("要重新審查", self.err)
        self.one["baseRefName"] = "feat/big"
        self.assertIn(f"--match-head-commit {new}", self.merge())


class NamedReviewers(ReadyPR):
    CONFIG = {"review": {"trusted_logins": ["Owner-1"]}}

    def test_only_the_listed_accounts_count(self):
        self.merge()
        self.one["comments"][0].update(authorAssociation="MEMBER", author={"login": "member-1"})
        self.merge(1)
        self.assertIn("沒有統籌的審查留言", self.err)
        del self.one["comments"][0]["author"]
        self.merge(1)


class StrictMerge(ReadyPR):
    CONFIG = {"strict": True}

    def test_a_bare_pass_cannot_be_merged(self):
        self.merge()
        self.one["body"] = PullRequest.HOLLOW
        self.merge(1)
        self.assertIn("只寫「通過」不算", self.err)


class StrictReview(ReadyPR):
    CONFIG = {"review": {"allow_base_merge_after_review": False}}

    def test_every_new_head_needs_its_own_review(self):
        new = self.update_branch()
        self.merge(1)
        self.assertIn("要重新審查", self.err)
        self.one["comments"].append(self.review(new))
        self.assertIn(f"--match-head-commit {new}", self.merge())


class RiskyMerge(ReadyPR):
    PATH = "ops/deploy.sh"

    def test_the_independent_review_is_reused_only_after_update_branch(self):
        new = self.update_branch()
        self.assertIn(f"--match-head-commit {new}", self.merge())
        self.one["headRefOid"] = self.commit("ops/deploy.sh", "y\n")
        self.one["comments"].append(self.review(self.one["headRefOid"]))
        self.by_hand(self.merge, "安全是因為")

    def setUp(self):
        super().setUp()
        self.one["labels"] = [{"name": "independent-review"}]
        self.one["comments"] = [self.review(self.head, f"\n- {self.PATH}：安全是因為 只讀；證明：test_ops 通過")]

    def test_the_proof_is_read_by_the_coordinator_but_the_review_itself_is_required(self):
        self.assertNotIn("安全是因為", self.merge())
        text = f"review：可合併，必修 0 項（head `{self.head}`）"
        self.one["comments"] = [self.comment(9, text, mark=True, where="pull")]
        self.assertIn("--match-head-commit", self.by_hand(self.merge, f"安全是因為 …；證明：…」：{self.PATH}"))
        self.one["comments"][0]["body"] = text + f"\n- {self.PATH}：安全是因為 <事實>；證明：<命令>\n\n<!-- dev-workflow:coordinator -->"
        self.by_hand(self.merge, "安全是因為")
        self.one["labels"] = []
        self.merge(1)
        self.assertIn("PR 檢查 d", self.err)
        self.one["labels"], self.one["comments"] = [{"name": "independent-review"}], []
        self.merge(1)
        self.assertIn("沒有統籌的審查留言", self.err)


class Close(Flow):
    def setUp(self):
        super().setUp()
        self.gh["issues"] = [self.issue(5)]
        self.snap()
        self.dispatch()
        self.head = self.commit("src/a.py", cwd=self.tree())
        self.git("merge", "-q", "--no-ff", "-m", "Merge", "task/5-fix")
        self.merged = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "origin", "master")
        self.one = self.pr(9, "task/5-fix", self.head, PR_BODY.format(memory="`a.md` 刪掉"), state="MERGED", mergeCommit={"oid": self.merged})
        self.five = self.issue(5, text=body(AC3.replace("[ ]", "[x]")), state="CLOSED")
        self.gh.update(issues=[], merged=[self.one])
        self.gh["runs"].append(self.run_row(2, self.merged))
        self.threads.append(self.five)

    def close(self, *more, code=0):
        self.snap()
        return self.cli("close", 5, *more, code=code)

    def test_check_deletes_nothing_and_apply_reads_back(self):
        self.assertIn("加 --apply", self.close())
        self.assertTrue(self.tree().exists())
        out = self.close("--apply")
        self.assertFalse(self.tree().exists())
        self.assertEqual(self.git("branch", "--list", "task/5-*"), "")
        self.assertIn("docker compose -p task-5 down --volumes", out)
        self.assertIn("記憶：`a.md` 刪掉", out)
        self.assertIn("可以結案；會刪：無", self.close())

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root 不受權限位元限制")
    def test_an_unwritable_place_stops_apply_before_anything_goes(self):
        """每個要寫的位置各鎖一次：先拒絕（1），不是刪到一半（3）。"""
        temp = self.home / "t5"
        temp.mkdir()
        (temp / "x").write_text("x", encoding="utf-8")
        self.snap()
        for folder in (self.root / ".git", self.tree().parent, self.home):
            with self.subTest(folder.name):
                folder.chmod(0o500)
                try:
                    self.assertIn("--apply 會拒絕", self.cli("close", 5))
                    self.cli("close", 5, "--apply", code=1)
                finally:
                    folder.chmod(0o700)
                self.assertIn("什麼都沒刪", self.err)
                self.assertIn(f"{folder} 寫不進去", self.err)
                self.assertTrue((self.tree() / "src" / "a.py").exists())
                self.assertNotEqual(self.git("branch", "--list", "task/5-fix"), "")
                self.assertTrue((temp / "x").exists())
                self.assertFalse((self.logs / "closed" / "5.json").exists())
        self.cli("close", 5, "--apply")
        self.assertFalse(self.tree().exists() or temp.exists())

    def test_red_main_line_cannot_be_closed(self):
        self.gh["runs"].append(self.run_row(3, self.merged, "failure"))
        self.close(code=1)
        self.assertIn("先修主線，不能結案", self.err)
        self.gh["runs"] = [self.run_row(2, self.merged), self.run_row(4, "f" * 40, "failure")]
        self.close(code=1)
        self.assertIn("最新的 CI 是紅的", self.err)

    def test_dirty_or_unmerged_work_is_kept(self):
        (self.tree() / "new.txt").write_text("x", encoding="utf-8")
        self.close("--apply", code=1)
        self.commit("src/c.py", cwd=self.tree())
        self.close("--apply", code=1)
        self.assertIn("不在 origin/master", self.err)
        self.assertTrue((self.tree() / "new.txt").exists())

    def test_an_open_ac_needs_a_promise(self):
        self.five["body"] = self.five["body"].replace("[x] AC-2", "[ ] AC-2")
        self.close(code=5)
        self.assertIn("AC-2", self.err)
        self.cli("commit", "add", "--url", "https://github.com/o/app/issues/5#issuecomment-1", "--due", "2026-12-28T15:00+08:00", "--text", "AC-1～AC-3 讀回")
        self.assertIn("未兌現的承諾", self.close())

    def test_a_date_or_a_reversed_range_is_no_promise(self):
        self.five["body"] = self.five["body"].replace("[x] AC-2", "[ ] AC-2").replace("[x] AC-1", "[ ] AC-1")
        add = lambda text, *more: self.cli("commit", "add", "--url", "https://github.com/o/app/issues/5#issuecomment-1",  # noqa: E731
                                    "--due", "2026-12-28T15:00+08:00", "--text", text, *more)
        add("AC-1 ~ 3/24 讀回")
        self.close(code=5)
        self.assertIn("：AC-2 沒勾", self.err)
        add("AC-3～1 讀回", "--replaces", "c1")
        self.close(code=5)
        self.assertIn("：AC-1、AC-2 沒勾", self.err)
        add("AC-1～3 讀回", "--replaces", "c2")
        self.close()

    def test_an_ac_written_another_way_is_a_reminder(self):
        self.five["body"] = self.five["body"].replace("[x] AC-2", "[ ] **AC-2**")
        self.assertIn("人工核對（不擋）：AC-2 沒勾", self.close())
        self.strict()
        self.close(code=5)

    def test_an_open_issue_is_a_reminder(self):
        self.five["state"] = "OPEN"
        self.by_hand(lambda c: self.close(code=c), "gh issue close 5")

    def test_named_files_must_be_kept_first(self):
        data = self.write("家 目錄/t5/out/q4.txt", "結果")
        self.five["comments"] = [self.comment(5, "回報：輸出在 `~/t5/out/q4.txt`")]
        self.close("--apply", code=1)
        self.assertIn("t5/out", self.err)
        self.assertTrue(data.exists() and self.tree().exists())
        store = "家 目錄/app-data/evidence/5"
        kept = self.write(f"{store}/out/q4.txt", "結果")
        self.write(f"{store}/SHA256SUMS", f"{'0' * 64}  out/q4.txt\n")
        self.close("--apply", code=1)
        self.assertIn("雜湊不符", self.err)
        self.write(f"{store}/SHA256SUMS", f"{hashlib.sha256('結果'.encode()).hexdigest()}  out/q4.txt\n")
        self.close("--apply")
        self.assertFalse(data.exists())
        self.assertTrue(kept.exists())

    def test_protected_directories_are_never_deleted(self):
        link = self.box / "連結"
        link.symlink_to(self.box / "origin-id-app.git")
        nested = self.box / "裡面有 repo"
        self.git("init", "-q", str(nested / "x"))
        for folder in (self.home, self.box, self.root, self.home / "app-data", self.tree(), link, nested, "/"):
            self.close("--extra-dir", folder, "--apply", code=1)
            self.assertIn("不能刪", self.err)
        self.assertTrue(self.tree().exists())

    def test_only_a_folder_named_after_the_issue_goes(self):
        keep = [self.write(f"家 目錄/{name}/a.txt", "x") for name in ("Documents", "t55", "t6/5x", "x15", "photos-5", "backup-2026-5", "5", "xt5")]
        for f in keep:
            self.close("--extra-dir", f.parent, "--apply", code=1)
            self.assertIn("看不出是 #5 的暫存", self.err)
            self.assertTrue(f.exists())
        gone = [self.write(f"{name}/a.txt", "x").parent for name in ("家 目錄/t5-logs", "家 目錄/x/app-task-5/deep", "t5.out", "issue_5")]
        self.close(*(x for f in gone for x in ("--extra-dir", f)), "--apply")
        self.assertFalse(any(f.exists() for f in gone))

    def test_an_active_terminal_blocks_it(self):
        fake = self.write("bin/orca", f"#!{sys.executable}\nimport json, os\nprint(json.dumps({{'result': {{'terminals': "
                          "[{'handle': 'term_9', 'title': '#5', 'worktreePath': os.environ['TREE']}]}}))\n")
        fake.chmod(0o755)
        f = self.root / ".devflow" / "workflow.json"
        f.write_text(f.read_text(encoding="utf-8").replace('"git"', '"orca"'), encoding="utf-8")
        self.snap()
        self.cli("close", 5, "--apply", env={"DEVFLOW_TOOL_ORCA": str(fake), "TREE": str(self.tree())}, code=1)
        self.assertIn("orca terminal close --terminal term_9", self.err)

    def test_a_second_mistake_is_shown_at_the_close(self):
        url = "https://github.com/o/app/issues/{}#issuecomment-{}"
        none = self.write("search.json", [])
        self.cli("lesson", "record", "--key", "漏跑 lint", "--url", url.format(3, 1), code=1)
        self.assertIn("gh search issues", self.err)
        self.assertIn("第一次", self.cli("lesson", "record", "--key", "漏跑 lint", "--url", url.format(3, 1), "--search-file", none))
        self.assertIn("第二次", self.cli("lesson", "record", "--key", "漏跑 Lint", "--url", url.format(5, 2)))
        self.by_hand(lambda c: self.close(code=c), "同類錯誤第二次還沒有檢查")
        self.cli("lesson", "task", "--key", "漏跑 lint", "--issue", 12)
        self.assertNotIn("同類錯誤", self.close())


class Lesson(Flow):
    def test_the_rule_table_is_a_reminder(self):
        f = self.root / ".devflow" / "workflow.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        data["lessons"] = {"table": "RULES.md"}
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.commit("src/a.py", "ok = False\n")
        self.git("push", "-q", "origin", "master")
        self.commit("src/a.py", "ok = True\n")
        self.commit("tests/t.py", "import sys; sys.path[:0] = ['src']; import a; assert a.ok\n")

        def prove(code):
            self.git("commit", "-qam", "換模式")  # 證明的是 commit，設定也要先提交
            return self.prove(code, sys.executable, "-B", "tests/t.py")
        self.by_hand(prove, "RULES.md 沒有更新")

    def prove(self, code, *cmd, path="src/a.py"):
        return self.cli("lesson", "prove", "--key", "k", "--layer", "測試", "--base", "origin/master", "--path", path, "--", *cmd, code=code)

    def test_the_check_must_fail_on_the_old_code(self):
        self.commit("src/a.py", "ok = False\n")
        self.git("push", "-q", "origin", "master")
        self.commit("src/a.py", "ok = True\n")
        self.commit("tests/t.py", "import sys; sys.path[:0] = ['src']; import a; assert a.ok\n")
        self.assertIn("exit 1", self.prove(0, sys.executable, "-B", "tests/t.py"))
        self.assertEqual(self.lines("lessons.jsonl")[0]["red_exit"], 1)
        self.prove(1, sys.executable, "-c", "pass")
        self.assertIn("擋不住", self.err)
        self.prove(1, sys.executable, "-c", "raise SystemExit(1)")
        self.prove(1, "true", path="docs/")
        self.assertEqual(self.git("worktree", "list").count("\n"), 0)
