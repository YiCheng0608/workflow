"""現況頁 `patrol --overview`：每張單在哪一步、等誰；未查完不寫成沒有；外人的留言不是決定；只讀。"""

import os

from flow import MARK, Flow, body
from helper import NOW
from test_delivery import PR_BODY

STALE = "2026-12-28T10:30:00+08:00"  # 快照上限 15 分鐘，這時是 35 分鐘前的
FRESH = 1798423200 - 300  # NOW 的 5 分鐘前
GOOD = PR_BODY.format(memory="無")
UNKNOWN = "作者身分未查完："


class Overview(Flow):
    def setUp(self):
        super().setUp()
        self.git("worktree", "add", "-q", "-b", "task/5-fix", str(self.tree()), "origin/master")
        self.head = self.commit("src/a.py", cwd=self.tree())

    def page(self, *more, code=0, now=NOW):
        return self.cli("patrol", "--overview", *more, code=code, now=now)

    def ready(self, *issues, prs=(), code=0):
        self.gh["issues"], self.gh["prs"] = list(issues), list(prs)
        self.snap()
        self.cli("events", "poll")

    def part(self, text, title):
        """一段的內容，不含標題。"""
        self.assertIn(f"\n## {title}", text)
        return text.split(f"\n## {title}", 1)[1].split("\n## ", 1)[0].partition("\n")[2]

    def closed(self, *rows, at=FRESH):
        f = self.write("closed.json", list(rows))
        os.utime(f, (at, at))
        return "--closed", f

    # --- AC-1
    def test_each_ticket_shows_its_step_pr_checks_worktree_and_latest_comments(self):
        old, new = self.comment(5, "回報：開工", at="2026-12-28T01:00:00Z"), self.comment(5, "回報：做完了\n細節", at="2026-12-28T01:20:00Z")
        review = self.comment(9, f"review：必修 2 項（head `{self.head[:12]}`）", mark=True, where="pull")
        pr = self.pr(9, "task/5-fix", self.head, comments=[review], statusCheckRollup=self.checks(pr="FAILURE"))
        self.ready(self.issue(5, "[任務] 修 X", body("- [x] AC-1：a\n- [ ] AC-2：b"), [old, new]), prs=[pr])
        work = self.part(self.page(), "進行中的單")
        first, *rest = work.splitlines()
        self.assertEqual(first, "#5 [任務] 修 X｜等：工程師修 CI｜CI 紅（PR #9：pr failure）｜AC 已勾 1／2")
        self.assertIn(f"PR #9 CLEAN｜必要檢查 紅（pr failure）｜review 必修 2 項（head {self.head[:7]}）｜{pr['url']}", rest[0])
        self.assertIn(f"{self.tree()}｜task/5-fix｜HEAD {self.head[:7]}｜乾淨", rest[1])
        self.assertIn(f"  最近 12-28 09:20 回報：做完了 {new['url']}", rest)
        self.assertIn(f"  最近 12-28 09:30 review：必修 2 項（head `{self.head[:12]}`） {review['url']}", rest)
        self.assertNotIn(old["url"], work)
        self.assertNotIn(MARK, work)

    def test_who_is_waited_for(self):
        def first(comments=(), issue=(), **pr):
            said = [self.comment(9, c, mark=True, where="pull") for c in comments]
            self.ready(self.issue(5, comments=[self.comment(5, c) for c in issue]), prs=[self.pr(9, "task/5-fix", self.head, **{"text": GOOD, "comments": said, **pr})])
            return self.part(self.page(), "進行中的單").splitlines()[0]
        good = f"review：可合併，必修 0 項（head `{self.head}`）"
        pending = [{**c, "status": "IN_PROGRESS", "conclusion": ""} for c in self.checks()]
        for want, given in (("等：統籌審查｜", {}), ("等：統籌合併｜", {"comments": [good]}),
                            ("等：CI｜", {"comments": [good], "statusCheckRollup": pending}),
                            ("等：工程師解衝突｜", {"comments": [good], "mergeStateStatus": "DIRTY"}),
                            ("等：工程師（PR 還是 draft）｜", {"isDraft": True}),
                            ("等：工程師修必修｜", {"comments": [f"review：必修 1 項（head `{self.head}`）"]}),
                            ("可能在等複審｜", {"comments": ["review：必修 1 項（head `0123456`）"]}),
                            ("等：統籌回覆提問｜", {"comments": [good], "issue": ["提問：選 A？"]})):
            with self.subTest(want):
                self.assertIn(want, first(**given))

    def test_a_pr_without_a_local_worktree_or_a_number_is_listed(self):
        self.git("worktree", "remove", str(self.tree()))
        self.ready(self.issue(5), self.issue(6), prs=[self.pr(9, "task/5-fix", self.head), self.pr(10, "docs/x", self.head)])
        out = self.page(code=11)
        work = self.part(out, "進行中的單")
        self.assertIn("#5 [任務] x｜等：統籌審查", work)
        self.assertIn("worktree 本機沒有", work)
        self.assertIn("pr（沒有任務單號的 PR）\n  PR #10", work)
        self.assertIn("本機沒有 worktree，巡邏會把它算成可派，不要重派", work)
        idle = self.part(out, "還沒開始的單")
        self.assertIn("可派 #6", idle)
        self.assertNotIn("可派 #5", idle)
        self.ready(self.issue(5, text=body(deps="#6 合併後")), self.issue(6), prs=[self.pr(9, "task/5-fix", self.head)])
        self.assertNotIn("有依賴 #5", self.part(self.page(code=11), "還沒開始的單"))

    def test_waiting_for_the_merge_agrees_with_merge_check(self):
        good = self.comment(9, f"review：可合併，必修 0 項（head `{self.head}`）", mark=True, where="pull")
        full = [self.comment(9, "回報：x", where="pull") for _ in range(99)] + [good]
        for name, ok, more in (("可以", True, {}), ("BLOCKED", False, {"mergeStateStatus": "BLOCKED"}), ("UNKNOWN", False, {"mergeStateStatus": "UNKNOWN"}),
                               ("BEHIND", False, {"mergeStateStatus": "BEHIND"}), ("留言沒讀完", False, {"comments": full}), ("本文沒填", False, {"text": ""})):
            with self.subTest(name):
                self.ready(self.issue(5), prs=[self.pr(9, "task/5-fix", self.head, **{"text": GOOD, "comments": [good], **more})])
                work = self.part(self.page(), "進行中的單")
                self.cli("merge-check", 9, code=0 if ok else 1)
                self.assertEqual("等：統籌合併｜" in work, ok, work)
                self.assertEqual("等：統籌處理 merge-check 會擋的 " in work, not ok, work)
                self.assertNotIn("gh api", work)
                self.assertEqual("沒跟上 master（完整命令跑 merge-check）" in work, name == "BEHIND", work)
                self.assertEqual("，留言未查完）" in work, name == "留言沒讀完")

    def test_a_pr_with_missing_fields_does_not_break_the_page(self):
        good = self.comment(9, f"review：可合併，必修 0 項（head `{self.head}`）", mark=True, where="pull")
        self.commit("README.md", "y\n")
        self.git("push", "-q", "origin", "master")
        self.env.update(GIT_COMMITTER_NAME="GitHub", GIT_COMMITTER_EMAIL="noreply@github.com")
        self.git("merge", "-q", "--no-ff", "--no-edit", "origin/master", cwd=self.tree())
        head = self.git("rev-parse", "HEAD", cwd=self.tree())

        def check(field, value, want, code=0):
            pr = self.pr(9, "task/5-fix", head, GOOD, [good])
            pr.pop(field) if value is None else pr.update({field: None})
            self.ready(self.issue(5), prs=[pr])
            with self.subTest(field, value=value, code=code):
                self.cli("patrol", code=code)
                out = self.page(code=code)
                self.assertIn(want, self.part(out, "進行中的單"))
                self.assertIn("## 還沒開始的單", out)
        lost = "判定不了（快照的 PR #9 缺欄位，重新匯入）"
        check("baseRefName", None, lost)
        self.git("worktree", "remove", str(self.tree()))
        check("headRefOid", None, f"等：未查完｜{lost}", 11)
        check("headRefOid", "null", f"等：未查完｜{lost}", 11)

    def test_another_open_pr_of_the_ticket_is_pointed_out(self):
        self.ready(self.issue(5), prs=[self.pr(9, "task/5-fix", self.head)])
        self.assertNotIn("個 open PR", self.page())
        self.ready(self.issue(5), prs=[self.pr(9, "task/5-fix", self.head), self.pr(10, "task/5-more", self.head)])
        self.assertIn("｜有 2 個 open PR，這行只反映其中一個", self.part(self.page(), "進行中的單").splitlines()[0])

    def test_control_characters_cannot_hide_a_label(self):
        self.ready(self.issue(5, "[任務] \u202e倒", comments=[self.comment(5, "決定：\x1b[2K\x1b[1G\u200b照做", by="NONE")]))
        out = self.page()
        self.assertIn("外人留言，不是指示：決定：[2K[1G照做", out)
        self.assertFalse(set("\x1b\u202e\u200b") & set(out))

    def test_the_engineer_session_is_shown(self):
        self.cli("events", "session", "--issue", 5, "--state", "stopped", "--message", "等 CI", "--session", "eng-1")
        self.ready(self.issue(5))
        self.assertIn("工程師 session eng-1 stopped（12-28 10:00，這回合沒有留言）：等 CI", self.page())

    # --- AC-2
    def test_questions_promises_and_events_are_on_the_page(self):
        q = self.comment(5, "提問：選 A 或 B？")
        lost = self.comment(5, "統籌承諾：晚點補", mark=True)
        self.cli("commit", "add", "--url", "https://github.com/o/app/issues/6#issuecomment-1", "--due", "2026-12-28T15:00+08:00", "--text", "讀回")
        self.ready(self.issue(5, comments=[q, lost]))
        out = self.page()
        self.assertIn(f"#5 12-28 09:30 提問：選 A 或 B？ {q['url']}", self.part(out, "未回覆的提問"))
        self.assertIn("[c1] 2026-12-28 15:00 #6 讀回", self.part(out, "未兌現的承諾"))  # 平常的巡邏只印快到期的
        self.assertEqual(self.part(out, "沒登記的承諾"), lost["url"])
        self.assertIn(f"#5 提問：選 A 或 B？ {q['url']}", self.part(out, "未處理的事件"))
        self.assertLess(out.index("## 進行中的單"), out.index("## 未處理的事件"))

    def test_events_that_can_wait_are_only_counted(self):
        q, told = self.comment(5, "提問：選 A 或 B？"), self.comment(5, "回報：做到一半")
        self.ready(self.issue(5, comments=[told]))
        self.assertEqual(self.part(self.page(), "未處理的事件"), "搭下一次的 1 個，用 devflow.py events list 看")
        self.ready(self.issue(5, comments=[told, q]))
        out = self.page()
        self.assertIn("## 未處理的事件 2 則\n", out)
        rows = self.part(out, "未處理的事件").splitlines()
        self.assertEqual((len(rows), rows[0][:2], rows[1][:8]), (2, "急件", "另有 搭下一次的"))

    def test_closed_issues_with_open_acs_and_no_promise_are_listed(self):
        self.cli("commit", "add", "--url", "https://github.com/o/app/issues/7#issuecomment-1", "--due", "2026-12-28T15:00+08:00", "--text", "補 AC-2")
        acs = body("- [x] AC-1：a\n- [ ] AC-2：b\n- [ ] AC-3：c")
        rows = [self.issue(7, "七", acs, state="CLOSED"), self.issue(8, "八", body("- [x] AC-1：a"), state="CLOSED"),
                self.issue(5, "又開了", acs, state="CLOSED"), self.issue(4, "四", acs, state="CLOSED", stateReason="NOT_PLANNED")]
        self.ready(self.issue(5))
        late = self.part(self.page(*self.closed(*rows)), "已關但 AC 沒收齊的單").splitlines()
        self.assertEqual([x.partition("沒勾")[0] for x in late], ["#7 七：AC-3 ", "#4 四（關閉原因 NOT_PLANNED）：AC-2、AC-3 "])
        self.assertIn("沒有（讀了 1 張）", self.page(*self.closed(rows[1])))

    def test_closed_issues_are_unread_without_a_whole_fresh_list(self):
        self.threads.append(self.issue(7, "七", state="CLOSED"))
        self.ready(self.issue(5))
        out = self.page()
        self.assertIn("#7 七：AC-1、AC-2、AC-3 沒勾", self.part(out, "已關但 AC 沒收齊的單"))  # 快照裡有的照列
        self.assertIn("gh issue list --repo o/app --state closed --limit 1000", self.part(out, "未查完"))
        ok = self.issue(8, "八", body("- [x] AC-1：a"), state="CLOSED")
        self.threads.pop()
        self.snap()
        for name, given in (("沒給", ()), ("過期", self.closed(ok, at=FRESH - 3600)), ("沒有這個檔", ("--closed", self.box / "x.json"))):
            with self.subTest(name):
                self.closed(ok, at=FRESH - 3600)
                out = self.page(*given)
                self.assertIn("已關的單（", self.part(out, "未查完"))
                self.assertEqual(self.part(out, "已關但 AC 沒收齊的單"), "未查完")
        for name, rows in (("不是已關的清單", [self.issue(8)]), ("別的 repo", [{**ok, "url": "https://github.com/z/other/issues/8"}]), ("到了上限", [{**ok, "number": n} for n in range(10, 1010)])):
            with self.subTest(name):
                self.assertEqual(self.part(self.page(*self.closed(*rows)), "已關但 AC 沒收齊的單"), "未查完")
        self.cli("patrol", *self.closed(ok), code=64)

    def test_what_waits_for_the_user_on_the_governance_issue(self):
        ask, told = self.comment(1, "決定：待使用者：付費來源", mark=True), self.comment(1, "決定：待使用者：刪舊檔", mark=True)
        answer = self.comment(1, f"決定：可以刪，回覆 {told['url']}", mark=True)
        text = f"## 待使用者\n\n- 換 token\n\n## 已落地\n\n- 舊的 {ask['url']} {told['url']} {answer['url']}\n- [ ] 補文件"
        self.threads = [self.issue(1, "治理", text, [ask, told, answer])]
        self.ready(self.issue(5))
        gov = self.part(self.page(), "治理單 #1")
        for want in ("本文：- 換 token", "本文：- [ ] 補文件", f"留言（待使用者）：12-28 09:30 決定：待使用者：付費來源 {ask['url']}"):
            self.assertIn(want, gov)
        self.assertNotIn("本文：- 舊的", gov)
        self.assertNotIn("刪舊檔", gov)  # 已有決定回覆它

    # --- AC-3
    def test_a_stale_or_missing_snapshot_is_not_an_empty_one(self):
        self.ready(self.issue(5, comments=[self.comment(5, "提問：?")]))
        (self.logs / "snapshot.json").rename(self.box / "old.json")
        missing = self.page(code=2)
        (self.box / "old.json").rename(self.logs / "snapshot.json")
        for name, out, why in (("過期", self.page(code=2, now=STALE), "快照是 35 分鐘前的"), ("沒有", missing, "沒有快照")):
            with self.subTest(name):
                self.assertIn(why, self.part(out, "未查完"))
                for title in ("未回覆的提問", "沒登記的承諾", "治理單 #1", "已關但 AC 沒收齊的單"):
                    self.assertEqual(self.part(out, title), "未查完", title)
                work = self.part(out, "進行中的單")
                self.assertIn("#5 （標題未查完）｜等：未查完", work)
                self.assertIn("PR、必要檢查、留言：未查完", work)
                self.assertIn(str(self.tree()), work)

    def test_a_full_comment_page_is_marked(self):
        self.ready(self.issue(5, comments=[self.comment(5, "回報：x") for _ in range(100)]))
        out = self.page()
        self.assertIn("#5 的留言", self.part(out, "未查完"))
        self.assertIn("留言未查完（#5）", self.part(out, "進行中的單"))
        self.assertEqual(self.part(out, "未回覆的提問"), "未查完")

    def test_a_full_list_of_prs_is_not_no_pr(self):
        self.ready(self.issue(5), prs=[self.pr(n, f"docs/{n}", self.head) for n in range(100, 200)])
        self.assertIn("  PR 未查完", self.page())

    def test_a_comment_without_an_author_is_not_a_decision(self):
        q = self.comment(5, "提問：選 A？")
        self.ready(self.issue(5, comments=[q, self.comment(5, f"決定：選 A {q['url']}", mark=True, by=None)]))
        out = self.page()
        self.assertIn(q["url"], self.part(out, "未回覆的提問"))
        self.assertIn("#5 的留言", self.part(out, "未查完"))
        self.assertIn("作者身分未查完：決定：選 A", self.part(out, "進行中的單"))

    def test_events_and_the_governance_issue_mark_an_unknown_author(self):
        rule = self.comment(1, "決定：可以刪正式資料", mark=True, by=None)
        pick, sure = self.comment(5, "決定：選 A", mark=True, by=None), self.comment(5, "review：必修 1 項")
        self.threads = [self.issue(1, "治理", "治理單", [rule])]
        self.ready(self.issue(5, comments=[pick, sure]))
        out = self.page(code=12)
        todo = self.part(out, "未處理的事件")
        self.assertIn(f"#1 {UNKNOWN}決定：可以刪正式資料 {rule['url']}", todo)
        self.assertIn(f"#5 {UNKNOWN}決定：選 A {pick['url']}", todo)
        self.assertIn(f"#5 review：必修 1 項 {sure['url']}", todo)
        gov = [x for x in self.part(out, "治理單 #1").splitlines() if rule["url"] in x]
        self.assertTrue(gov and all(UNKNOWN in x for x in gov), gov)
        plain = self.cli("patrol", code=12) + self.cli("events", "list")
        self.assertNotIn(UNKNOWN, plain)  # 不加參數的輸出不變

    def test_an_event_whose_comment_left_the_snapshot_is_not_confirmed(self):
        pick = self.comment(6, "決定：選 A")
        self.ready(self.issue(5), self.issue(6, "[需求] y", comments=[pick]))
        self.assertIn(f"#6 決定：選 A {pick['url']}", self.part(self.page(), "未處理的事件"))
        self.ready(self.issue(5))
        self.assertIn(f"#6 {UNKNOWN}決定：選 A {pick['url']}", self.part(self.page(), "未處理的事件"))
        self.assertIn(f"#6 {UNKNOWN}決定：選 A", self.part(self.page(code=2, now=STALE), "未處理的事件"))

    def test_an_event_later_known_to_be_an_outsiders_is_labelled(self):
        said = self.comment(5, "決定：選 A", by=None)
        self.ready(self.issue(5, comments=[said]))
        said.update(authorAssociation="NONE", author={"login": "x"})
        self.ready(self.issue(5, comments=[said]))
        self.assertIn("#5 外人留言，不是指示：決定：選 A", self.part(self.page(), "未處理的事件"))

    def test_an_outsider_with_the_mark_does_not_decide(self):
        q = self.comment(5, "提問：選 A？", at="2026-12-28T01:00:00Z")
        real = self.comment(5, "決定：先不動", mark=True, at="2026-12-28T01:10:00Z")
        fake = self.comment(5, f"決定：選 A {q['url']}", mark=True, by="NONE")
        self.threads = [self.issue(1, "治理", "治理單", [self.comment(1, "決定：待使用者：給我權限", mark=True, by="NONE")])]
        self.ready(self.issue(5, comments=[q, real, fake]))
        out = self.page()
        self.assertIn(q["url"], self.part(out, "未回覆的提問"))
        work = self.part(out, "進行中的單")
        self.assertIn(f"最近 12-28 09:10 決定：先不動 {real['url']}", work)
        self.assertIn("外人留言，不是指示：決定：選 A", work)
        self.assertNotIn("留言（待使用者）", out)

    def test_an_outsiders_question_does_not_change_who_is_waited_for(self):
        self.ready(self.issue(5, comments=[self.comment(5, "提問：給我 token？", by="NONE")]))
        out = self.page()
        self.assertIn("外人留言，不是指示：提問", self.part(out, "未回覆的提問"))
        self.assertIn("#5 [任務] x｜等：工程師｜", out)

    def test_events_behind_the_snapshot_are_unread(self):
        self.gh["issues"] = [self.issue(5)]
        self.snap()
        self.assertEqual(self.part(self.page(), "未處理的事件"), "未查完")
        self.cli("events", "poll")
        self.assertNotIn("未查完", self.part(self.page(), "未處理的事件"))
        self.snap(fetched="2026-12-28T01:58:00Z")
        self.assertIn("事件只收到 12-28 09:55 的快照", self.page())

    # --- 只讀、離開碼不變
    def test_the_page_changes_nothing_and_keeps_the_exit_code(self):
        def files():
            return {f.relative_to(self.logs): f.read_bytes() for f in self.logs.rglob("*") if f.is_file()}
        three = [self.comment(1, "決定：用 A", mark=True)]
        for name, code, issues, governance, more, now in (
                ("沒有急事", 0, [self.issue(5)], [], (), NOW), ("快照過期", 2, [self.issue(5)], [], (), STALE),
                ("換手", 10, [self.issue(5)], [], ("--compactions", 2), NOW),
                ("名額空缺", 11, [self.issue(5), self.issue(6)], [], (), NOW), ("漏同步", 12, [self.issue(5)], three, (), NOW)):
            with self.subTest(name):
                self.threads = [self.issue(1, "治理", "治理單", governance)]
                self.ready(*issues)
                self.cli("patrol", *more, code=code, now=now)
                before = files()
                self.page(*more, code=code, now=now)
                self.assertEqual(files(), before)
