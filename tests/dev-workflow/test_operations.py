"""發布與回退、本人授權、研究循環、代理 hook。"""

import hashlib
import json
import os
import subprocess
import sys
from unittest import mock

import hook_cases
from flow import MARK, Flow
from helper import NOW, SKILL

from devflow import config, guard  # helper 把 Skill 的 scripts 放進 sys.path


class Release(Flow):
    CONFIG = {"release": {"deploy_command": ["bash", "ops/deploy.sh", "{tag}"], "blocking_jobs": ["daily"], "schema_command": ["show-schema"],
                          "forbidden_windows": [["08:10", "08:50"]], "cleanup_command": ["rmi", "app:{tag}"]},
              "paths": {"backup_dir": "../backups"}}

    def setUp(self):
        super().setUp()
        self.snap()
        self.tag("v1.0.0")

    def tag(self, name, bump=False):
        if bump:
            sha = self.commit("src/a.py", name)
            self.git("push", "-q", "origin", "master")
            self.gh["runs"].append(self.run_row(len(self.gh["runs"]) + 1, sha))
            self.snap()
        self.git("tag", "-a", name, "-m", name)
        self.git("push", "-q", "origin", name)

    def remote(self, name):
        return self.write("remote.txt", self.git("ls-remote", "origin", f"refs/tags/{name}", f"refs/tags/{name}^{{}}") + "\n")

    def state(self, at="2026-12-28T09:58:00+08:00", **more):
        return self.write("state.json", {"at": at, "running_jobs": [], "schema": "current", **more})

    def check(self, name, *more, code=0, now=NOW, **state):
        return self.cli("release", "check", name, "--remote-tag", self.remote(name), "--status", self.state(**state), *more, code=code, now=now)

    def deployed(self, name):
        self.check(name)
        self.cli("release", "record", name, "--result", "ok", "--status", self.state(readback={"tag": name, "commit": self.git("rev-parse", f"{name}^{{commit}}")}))

    def test_all_gates_then_the_command(self):
        self.assertIn("bash ops/deploy.sh v1.0.0", self.check("v1.0.0"))
        self.check("v1.0.0", code=1, running_jobs=["daily"])
        self.assertIn("daily 在執行", self.err)
        self.check("v1.0.0", code=1, schema="behind")
        self.assertIn("先備份並驗證", self.err)
        self.check("v1.0.0", code=1, schema="ahead")
        self.check("v1.0.0", code=2, at="2026-12-28T09:00:00+08:00")
        self.cli("release", "check", "1.0", "--status", self.state(), code=1)
        self.cli("release", "check", "v1.0.0", "--status", self.state(), code=1)
        self.assertIn("git ls-remote", self.err)

    def test_the_window_includes_both_ends(self):
        for clock, code in (("08:09:59", 0), ("08:10:00", 1), ("08:50:00", 1), ("08:50:01", 0)):
            now = f"2026-12-28T{clock}+08:00"
            self.snap(now=now, fetched="2026-12-28T00:08:00Z" if clock < "08:20" else "2026-12-28T00:48:00Z")
            self.check("v1.0.0", now=now, code=code, at=now)

    def test_how_a_tag_is_made_is_a_reminder(self):
        self.git("tag", "light")
        self.git("push", "-q", "origin", "light")
        self.assertIn("ops/deploy.sh light", self.by_hand(lambda c: self.check("light", code=c), "tag 名稱不符", "不是 annotated tag"))
        self.check("x;y", code=1)
        self.assertIn("只能有英數字", self.err)

    def test_a_tag_off_the_main_line_needs_only_its_own_ci(self):
        self.git("checkout", "-qb", "side")
        sha = self.commit("src/side.py")
        self.git("tag", "-a", "v2.0.0", "-m", "side")
        self.git("push", "-q", "origin", "v2.0.0")
        self.git("checkout", "-q", "master")
        self.check("v2.0.0", code=1)
        self.assertIn("快照沒有", self.err)
        self.gh["runs"].append(self.run_row(5, sha, "failure", branch="side"))
        self.snap()
        self.check("v2.0.0", code=1)
        self.assertIn("CI 是 failure", self.err)
        self.gh["runs"].append(self.run_row(6, sha, branch="side"))
        self.gh["runs"].append(self.run_row(7, "f" * 40, "failure"))
        self.snap()
        self.by_hand(lambda c: self.check("v2.0.0", code=c), "的 commit 不在 origin/master", "最新的 CI 是紅的")

    def test_a_moved_or_red_tag_is_refused(self):
        self.git("tag", "-d", "v1.0.0")
        self.commit("src/b.py")
        self.git("push", "-q", "origin", "master")
        self.git("tag", "-a", "v1.0.0", "-m", "moved")
        self.check("v1.0.0", code=1)
        self.assertIn("遠端的 v1.0.0 和本機不同", self.err)
        self.assertIn("快照沒有", self.err)

    def test_success_needs_the_readback_and_rollback_a_known_version(self):
        self.check("v1.0.0")
        self.cli("release", "record", "v1.0.0", "--result", "ok", "--status", self.state(readback={"tag": "v0.9.0", "commit": "x"}), code=1)
        self.deployed("v1.0.0")
        self.cli("release", "check", "v1.0.0", "--rollback", "--status", self.state(), code=1)
        self.tag("v1.1.0", bump=True)
        self.deployed("v1.1.0")
        self.assertIn("前一版 v1.0.0", self.cli("release", "list"))
        self.gh["runs"][-1]["conclusion"] = "failure"  # 主線紅時仍要能回退
        self.snap()
        self.assertIn("deploy.sh v1.0.0", self.cli("release", "check", "v1.0.0", "--rollback", "--status", self.state()))
        self.cli("release", "check", "v1.0.0", "--rollback", "--status", self.state(schema="ahead"), code=1)
        self.assertIn("備份還原", self.err)

    def test_old_backups_go_only_after_the_new_one_checks_out(self):
        self.write("backups/pre-v1.0.0-1/db", "old")
        self.write("backups/pre-v1.1.0-2/db", "new")
        self.cli("release", "backup-check", "pre-v1.1.0-2", code=1)
        self.write("backups/pre-v1.1.0-2/SHA256SUMS", f"{hashlib.sha256(b'new').hexdigest()}  db\n")
        self.assertIn("可以刪：" + str(self.box / "backups" / "pre-v1.0.0-1"), self.cli("release", "backup-check", "pre-v1.1.0-2"))
        self.assertTrue((self.box / "backups" / "pre-v1.0.0-1").exists())


class Authorize(Flow):
    def grant(self, target, typed):
        import pty
        master, slave = pty.openpty()
        p = subprocess.Popen([sys.executable, "-B", str(self.script), "--now", NOW, "authorize", "grant", "--action", "payment", "--target", target],
                             cwd=self.root, env=self.env, stdin=slave, stdout=slave, stderr=subprocess.PIPE)
        os.close(slave)
        os.write(master, (typed + "\n").encode())
        p.communicate(timeout=30)
        os.close(master)
        return p.returncode

    def use(self, target, code, now=NOW):
        self.cli("authorize", "use", "--action", "payment", "--target", target, code=code, now=now)

    def test_only_a_person_at_a_terminal_can_grant_and_once(self):
        self.cli("authorize", "grant", "--action", "payment", "--target", "vendor 100", stdin="vendor 100\n", code=1)
        self.assertIn("轉述無效", self.err)
        self.use("vendor 100", 1)
        self.assertEqual(self.grant("vendor 100", "好"), 1)
        self.assertEqual(self.grant("vendor 100", "vendor 100"), 0)
        self.use("vendor 200", 1)
        self.use("vendor 100", 1, now="2026-12-28T11:00:01+08:00")
        self.use("vendor 100", 0)
        self.use("vendor 100", 1)


class Research(Flow):
    CONFIG = {"research": {"enabled": True, "list_issue": 30, "synonyms": {"動能": ["動能", "momentum", "過去報酬"], "低波動": ["低波動", "low volatility"], "籌碼": ["法人"]}}}

    def topic(self, mechanism="過去報酬高的續強", **more):
        return self.write("topic.json", {"title": "t", "kind": "假設", "mechanism": mechanism, "data": "日線", "params": "N=10",
                                         "keywords": ["甲乙", "丙丁"], **more})

    def reg(self, id_, round_=1, code=0, judge=1, *more, **topic):
        return self.cli("research", "register", self.topic(**topic), "--id", id_, "--round", round_, "--judge", judge, *more, code=code)

    def report(self, **more):
        return self.write("r.json", {"days": 600, "excess_mean": 0.1, "excess_t": 2.5, "absolute_mean": 0.1, "includes_delisted": True, **more})

    def seg(self, id_, seg, code=0, **more):
        self.cli("research", "segment", id_, seg, "--start", code=code)
        return "" if code else self.cli("research", "segment", id_, seg, "--report", self.report(**more))

    def test_a_renamed_topic_is_the_same_topic(self):
        self.reg("A1")
        self.assertIn("重複：A1", self.cli("research", "check", self.topic("Momentum 前段班", title="全新名稱", params="N=50"), code=1))
        self.assertIn("疑似：A1", self.cli("research", "check", self.topic("動能加上低波動"), code=3))
        self.cli("research", "check", self.topic("動能加上低波動", not_same=[{"id": "A1", "why": "另加低波動"}]))
        self.cli("research", "check", self.topic("法人買超"))
        self.cli("research", "check", self.write("bad.json", {"titel": "x"}), code=64)

    def test_registering_against_the_check_is_a_reminder(self):
        self.reg("A1")
        self.by_hand(lambda c: self.reg("A2", 1, c, mechanism="Momentum 前段班"), "重複")
        self.reg("A2", 1, 1, mechanism="法人買超")  # 編號用過仍拒絕
        self.reg("A3", 1, 1, mechanism="沒有登記過的說法")
        self.assertIn("同義詞表沒有這個機制", self.err)

    def test_the_order_of_rounds_is_a_reminder(self):
        self.by_hand(lambda c: self.reg("B1", 2, c, mechanism="法人買超", params=""), "一組固定的參數")
        self.by_hand(lambda c: self.reg("B2", 1, c, mechanism="低波動"), "不補登舊的一輪")

    def test_a_full_round_and_a_second_segment_are_reminders(self):
        f = self.root / ".devflow" / "workflow.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        data["research"]["max_per_round"] = 1
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.reg("C1")
        self.by_hand(lambda c: self.reg("C2", 1, c, mechanism="法人買超"), "一輪最多 1 個")
        self.seg("C1", "探索段")
        self.by_hand(lambda c: self.reg("C3", 2, c, **{"continues": {"id": "C1", "segment": "驗證段"}}), "同一假設的下一段不另登記")

    def test_reopening_needs_a_recorded_condition_and_new_evidence(self):
        self.reg("A1")
        f = self.root / ".devflow" / "research" / "topics.json"
        doc = json.loads(f.read_text(encoding="utf-8"))
        doc["entries"][0].update(state="沒有通過（探索段）", issues=[7], reopen=[{"n": 1, "text": "歷史滿 5 年", "at_least": {"年": 5}}])
        f.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

        def claim(issue, years):
            return self.topic(reopen=[{"id": "A1", "n": 1, "evidence": f"https://github.com/o/app/issues/{issue}", "measured": {"年": years}}])
        self.cli("research", "check", claim(8, 4), code=1)
        self.cli("research", "check", claim(7, 6), code=1)
        self.cli("research", "check", claim(8, 6))

    def test_segments_run_in_order_and_validation_only_once(self):
        self.reg("A1")
        self.seg("A1", "驗證段", code=1)
        self.assertIn("探索通過", self.seg("A1", "探索段"))
        self.by_hand(lambda c: self.reg("A2", code=c, mechanism="法人買超"), "已經開始跑")
        self.cli("research", "segment", "A1", "驗證段", "--start")
        self.cli("research", "segment", "A1", "驗證段", "--start", code=1)
        self.assertIn("前瞻觀察", self.cli("research", "segment", "A1", "驗證段", "--report", self.report(days=300, excess_t=1.9)))
        strong = self.write("c.md", "策略有效")
        self.by_hand(lambda c: self.cli("research", "conclude", "A1", "--file", strong, code=c), "比判定")
        self.cli("research", "conclude", "A1", "--file", self.write("c.md", "探索段：探索通過；驗證段：前瞻觀察"))

    def test_judgement(self):
        for i, (first, second, want) in enumerate([
                ({"days": 499}, None, "無法判定"), ({"includes_delisted": False}, None, "無法判定"), ({"excess_t": 1.99}, None, "沒有通過（探索段）"),
                ({}, {"excess_t": 2.0}, "通過"), ({}, {"excess_mean": -0.1, "excess_t": 3}, "驗證段反轉"), ({}, {"absolute_mean": -0.1}, "沒有通過（驗證段）")], 1):
            self.reg(f"B{i}", i, 0, 1, "--decision", "https://github.com/o/app/issues/1#issuecomment-5", mechanism="過去報酬",
                     **({"decision": "https://github.com/o/app/issues/1#issuecomment-5"} if i > 1 else {}))
            out = self.seg(f"B{i}", "探索段", **first)
            if second is not None:
                out = self.seg(f"B{i}", "驗證段", **{"days": 250, **second})
            self.assertIn(f"：{want} ", out)

    def test_the_threshold_rises_with_the_count(self):
        sys.path.insert(0, str(self.script.parent))
        from devflow.research import threshold
        p = {"research": {"base_alpha": 0.025, "correction_after": 20, "base_t": 2.0}}
        self.assertEqual([round(threshold(p, n), 3) for n in (20, 22, 26, 30, 34, 37)], [2.0, 3.052, 3.102, 3.144, 3.180, 3.205])

    def test_next_and_the_stop_rule(self):
        self.threads.append(self.issue(30, "清單", "| 1 | 動能 | 新一輪 | x | 候選 |\n| 2 | 甲 | 新一輪 | x | 完成 #3 |"))
        self.snap()
        out = self.cli("research", "next")
        self.assertIn("第 1 項 動能", out)
        self.assertIn("同一輪就找下一批", out)
        self.gh["issues"] = [self.issue(5)]
        self.snap()
        self.cli("research", "next", code=10)
        self.gh["issues"] = [self.issue(n, "[任務] r", text="依賴的任務／資料：#5 合併後", labels=[{"name": "research-loop"}]) for n in (5, 6)]
        self.gh["issues"][0]["body"] = "依賴的任務／資料：#6 合併後"
        self.snap()
        self.cli("research", "next", code=11)
        self.gh["issues"] = []
        self.snap()
        for i, m in ((1, "動能"), (2, "低波動")):
            self.reg(f"A{i}", i, mechanism=m)
            self.seg(f"A{i}", "探索段", excess_t=0.5)
        self.assertIn("停止同一類研究", self.cli("research", "next", code=12))
        self.by_hand(lambda c: self.reg("A3", 3, code=c, mechanism="法人買超"), "開新一輪要附統籌決定")

    def test_no_topic_lasts_until_an_input_changes(self):
        c = self.comment(30, "沒有可開的項目：都評估過", mark=True)
        self.threads.append(self.issue(30, "清單", "表", [c]))
        self.snap()
        self.cli("research", "no-topic", "--url", c["url"])
        self.assertIn("已查過", self.cli("patrol", code=13))
        self.threads[-1]["body"] = "表改了"
        self.snap()
        self.assertNotIn("已查過", self.cli("patrol", code=13))

    def test_descriptive_backtests_need_approval_first(self):
        d = self.comment(5, "決定：核准", mark=True)
        self.gh["issues"] = [self.issue(5, comments=[d])]
        self.snap()
        text = "".join(f"## {x}\n\n有寫\n\n" for x in ("每種結果改變什麼決定", "對照組", "重複比對", "定義、耗時上限與停止條件"))
        self.cli("research", "explore-check", "--file", self.write("e.md", text), "--decision", d["url"])
        short = self.write("s.md", text[:20])
        self.by_hand(lambda c: self.cli("research", "explore-check", "--file", short, "--decision", d["url"], code=c), "缺「對照組」")
        d["authorAssociation"] = "NONE"
        self.snap()
        self.cli("research", "explore-check", "--file", self.write("e.md", text), "--decision", d["url"], code=1)
        d["authorAssociation"] = "OWNER"
        d["body"] = d["body"].replace("決定：", "回報：")  # 沒有核准就不能跑，和模式無關
        self.snap()
        self.cli("research", "explore-check", "--file", self.write("e.md", text), "--decision", d["url"], code=1)


class HookCase(Flow):
    CONFIG = {"release": {"deploy_command": ["bash", "ops/deploy.sh", "{tag}"]}}

    def hook(self, tool, code, session="eng-1", cwd=None, **given):
        return self.cli("hook", stdin=json.dumps({"session_id": session, "cwd": str(cwd or self.root), "hook_event_name": "PreToolUse",
                                           "tool_name": tool, "tool_input": given}), code=code)

    def bash(self, *commands, code=2, **kw):
        for c in commands:
            with self.subTest(c):
                out = self.hook("Bash", code, command=c, **kw)
                self.assertEqual(out, "")  # 放行就不出聲；提醒另用 noted 驗

    def noted(self, note, *commands, **kw):
        """同一個命令嚴格模式擋，預設放行並把提醒交給代理。"""
        for c in commands:
            with self.subTest(c):
                self.strict()
                self.hook("Bash", 2, command=c, **kw)
                self.assertIn(note, self.err)
                self.strict(False)
                out = json.loads(self.hook("Bash", 0, command=c, **kw))
                self.assertIn(note, out["systemMessage"])
                self.assertIn(note, out["hookSpecificOutput"]["additionalContext"])
                self.assertNotIn("permissionDecision", out["hookSpecificOutput"])


class Hook(HookCase):
    def test_dangerous_commands_are_blocked(self):
        data = self.home / "app-data"
        self.bash("git clean -fdx", "git stash", "cd x && git stash pop", "git push --force-with-lease", "git push origin +a:b",
                  "git push origin HEAD:master", "git push origin :v1.0.0", "git tag -d v1.0.0", "git -C a push -f")
        self.bash(f"rm -rf '{data}'", 'rm -rf "$HOME"', f"sudo rm -r '{data}/logs'", f"bash -c \"rm -rf '{data}'\"", f"find '{data}' -delete",
                  f"echo $(rm -rf '{data}')", "cd ~ && rm -rf app-data", "rm -rf ~/app-d*", "rm -rf ~/*", f"mv '{data}' /tmp/x")
        self.bash(f"ls;rm -rf '{data}'", f"ls\n/bin/rm -rf '{data}'", f"if true; then rm -rf '{data}'; fi", 'rm -rf "${HOME}/app-data"', "env -u X git push -f",
                  "git   push  --force", f"bash <<'EOF'\nrm -rf '{data}'\nEOF", f"rm -rf '{self.home}'/app-data/", "(git stash pop)", "x=$(git stash pop)")
        self.bash("docker compose down -v", "docker compose -p app up -d", "docker volume rm app_data", "docker system prune",
                  "cat .env", "grep KEY config/.env.local", "orca worktree create --name x", "devflow.py authorize grant --action payment --target x",
                  "echo 'x")

    def test_ordinary_commands_pass(self):
        self.bash("git status", "git stash push -u -m mine", "git push origin task/5-fix", "rm -rf build", "cat .env.example",
                  "git commit -m \"don't rm -rf /; git stash pop\"", "docker compose -p task-5 down -v", "docker compose -p task-5 up --build",
                  "orca worktree create --name x --no-parent", "cat <<'EOF' > a\ngit stash pop\nit's\nEOF", "ls 2>&1 | head # don't", code=0)
        self.assertTrue((self.home / "app-data").exists())

    def test_files(self):
        self.hook("Edit", 2, file_path=str(self.root / "README.md"))
        self.assertIn("管理 checkout", self.err)
        self.hook("Read", 0, file_path=str(self.root / "README.md"))
        self.hook("Read", 2, file_path=".env")
        self.hook("Write", 2, file_path=str(self.logs / "commitments.jsonl"))
        self.hook("apply_patch", 2, command="*** Begin Patch\n*** Update File: README.md\n*** End Patch")
        tree = self.box / "task-5-fix"
        self.git("worktree", "add", "-q", "-b", "task/5-fix", str(tree))
        self.hook("Edit", 0, cwd=tree, file_path=str(tree / "README.md"))
        memory = self.home / ".claude" / "projects" / "x" / "memory" / "a.md"
        self.hook("Write", 2, cwd=tree, file_path=str(memory))
        self.hook("Write", 0, file_path=str(memory))

    def test_merge_needs_fresh_evidence_for_the_same_head(self):
        self.git("checkout", "-qb", "docs/a")
        head = self.commit("docs/a.md")
        self.git("checkout", "-q", "master")
        self.gh["prs"] = [self.pr(9, "docs/a", head, "文件", [self.comment(9, f"review：可合併，必修 0 項（head `{head}`）", mark=True)])]
        self.snap()
        good = f"gh pr merge 9 --merge --match-head-commit {head}"
        self.bash(good, session="coord-1")
        self.cli("merge-check", 9)
        self.bash(good, session="coord-1", code=0)
        self.bash(good, session="coord-2")
        self.bash("gh pr merge 9 --merge", good.replace("--merge ", "--squash "), good + " --admin", good.replace(head, "0" * 40),
                  "gh api -X PUT repos/o/app/pulls/9/merge", session="coord-1")

    def test_deploy_needs_a_release_check(self):
        self.bash("bash ops/deploy.sh v1.0.0", session="coord-1")

    def test_comments_come_from_checked_files(self):
        ok, bad, marked = (self.write(n, t) for n, t in (("ok.md", "回報：x"), ("bad.md", "SECRET-1"), ("m.md", f"決定：x\n\n{MARK}")))
        self.bash(f"gh issue comment 5 --body-file '{ok}'", code=0)
        self.bash(f"gh pr comment 5 -F '{bad}'", "gh pr comment 5 --body SECRET-1", f"gh issue comment 5 --body-file '{marked}'",
                  f"gh issue comment 5 --body '決定：x\n\n{MARK}'", f"cat '{ok}' | gh issue comment 5 -F -", 'gh issue comment 5 --body "$X"',
                  "gh api -X POST repos/o/app/issues/5/comments -f body=x")
        self.noted("固定前綴", f"gh issue comment 5 --body-file '{self.write('free.md', '我想問一下')}'")
        self.bash(f"gh issue comment 5 --body-file '{marked}'", session="coord-1", code=0)
        self.noted("--role coordinator 產生", f"gh issue comment 5 --body-file '{ok}'", session="coord-1")
        self.noted("terminal 只傳連結", "orca terminal send --terminal t --text '改一下 a.py' --enter", session="coord-1")
        self.bash("orca terminal send --terminal t --text '請讀並處理：https://github.com/o/app/issues/5#issuecomment-9' --enter", session="coord-1", code=0)

    def test_shared_caches_are_left_to_the_coordinator(self):
        self.noted("不跑 prune", "docker image prune -f", "docker builder prune")
        self.bash("docker volume prune", "docker system prune -a")

    def test_a_retired_session_can_do_nothing(self):
        self.snap()
        self.cli("coordinator", "handoff")
        self.cli("coordinator", "take-over", "coord-1", "--terminal", "b", "--session", "coord-2")
        self.hook("Read", 2, session="coord-1", file_path="README.md")
        self.bash("ls", session="coord-1")
        self.bash("ls", session="coord-2", code=0)

    def test_unreadable_input_is_blocked_and_other_projects_are_left_alone(self):
        self.cli("hook", stdin="{", code=2)
        other = self.box / "別的"
        other.mkdir()
        self.bash("git stash pop", cwd=other, code=0)

    def test_turns(self):
        tree = self.box / "task-5-fix"
        self.git("worktree", "add", "-q", "-b", "task/5-fix", str(tree))

        def turn(event, **more):
            return self.cli("hook", stdin=json.dumps({"session_id": "eng-1", "cwd": str(tree), "hook_event_name": event, **more}))
        turn("UserPromptSubmit")
        self.assertIn('"block"', turn("Stop"))
        self.assertEqual(turn("Stop", stop_hook_active=True), "")
        state = lambda: json.loads((self.logs / "sessions" / "eng-1.json").read_text(encoding="utf-8"))  # noqa: E731
        self.assertEqual((state()["state"], state()["issue"]), ("stopped", 5))
        turn("UserPromptSubmit")
        self.bash(f"gh issue comment 5 --body-file '{self.write('ok.md', '回報：x')}'", cwd=tree, code=0)
        self.assertEqual(turn("Stop"), "")
        turn("Notification", notification_type="permission_prompt")
        self.assertEqual(state()["state"], "blocked")


class HookCommands(HookCase):
    """hook_cases 的整張表；同一個程序裡判斷，才跑得完。真的以 hook 程序執行的在 Hook。"""

    def setUp(self):
        super().setUp()
        self.tree5 = self.box / "task-5-fix"
        self.git("worktree", "add", "-q", "-b", "task/5-fix", str(self.tree5), "origin/master")  # 上游是 origin/master
        self.write("merge.graphql", "mutation{mergePullRequest(input:{}){x}}")
        self.write("read.graphql", "query{viewer{login}}")
        self.write("merge.json", {"query": "mutation{mergePullRequest(input:{}){x}}"})
        patch = mock.patch.dict(os.environ, self.env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def verdict(self, command, cwd):
        text = hook_cases.fill(command, self.home / "app-data", self.box)
        g = guard.Guard(config.Project(self.root, self.env), {"cwd": str(cwd), "session_id": "eng-1", "tool_name": "Bash", "tool_input": {"command": text}}, 0)
        try:
            g.before()
        except guard.Deny as e:
            return str(e)
        return ""

    def denied(self, commands, cwd):
        for c in commands:
            with self.subTest(c, cwd=cwd.name):
                self.assertTrue(self.verdict(c, cwd), "放行了")

    def allowed(self, commands, cwd):
        for c in commands:
            with self.subTest(c, cwd=cwd.name):
                self.assertEqual(self.verdict(c, cwd), "")

    def test_nothing_reaches_the_main_line(self):
        self.denied(hook_cases.PUSH, self.root)
        self.denied(hook_cases.PUSH_ANYWHERE, self.root)
        self.denied(hook_cases.PUSH_ANYWHERE, self.tree5)

    def test_the_configured_destination_counts(self):
        for key, value in (("remote.origin.push", "HEAD:refs/heads/master"), ("remote.origin.push", "+HEAD:refs/heads/x"),
                           ("remote.origin.mirror", "true"), ("push.default", "upstream"), ("push.default", "matching"),
                           ("alias.pub", "push origin master"), ("alias.pub", "!git push --force")):
            with self.subTest(key, value=value):
                self.git("config", key, value)
                self.assertTrue(self.verdict("git pub" if key == "alias.pub" else "git push", self.tree5))
                self.git("config", "--unset", key)
        self.allowed(["git push"], self.tree5)

    def test_an_integration_branch_is_a_main_line_too(self):
        f = self.root / ".devflow" / "workflow.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "integration_branches": ["feat/big"]}), encoding="utf-8")
        self.denied(["git push origin feat/big", "gh api -X PATCH repos/o/app/git/refs/heads/feat%2Fbig -f sha=a"], self.tree5)

    def test_wrappers_do_not_hide_the_command(self):
        self.denied(hook_cases.WRAPPED, self.tree5)

    def test_the_api_is_no_way_around(self):
        self.denied(hook_cases.API, self.tree5)

    def test_env_files(self):
        self.denied(hook_cases.ENV, self.tree5)
        (self.tree5 / ".env").write_text("FAKE=1\n", encoding="utf-8")
        (self.tree5 / "plain.txt").symlink_to(self.tree5 / ".env")
        self.denied(["cat plain.txt", "grep -rn FAKE .", "grep -rn FAKE", "rg --hidden FAKE", "rg -uu FAKE", "cp -r . /tmp/x", "tar cf x.tar .",
                     "find . -type f | xargs cat", 'cd "$SOMEWHERE" && grep -rn FAKE .', "find . -type f -exec cat {} ;", "git grep --untracked FAKE", "cat .e*", "cat .en?", "cat .[e]nv", "tail .*"], self.tree5)
        self.allowed(["git grep FAKE", "rg FAKE", "grep FAKE README.md", "find . -name '*.md' | xargs cat", "ls -a", "grep '.*x' README.md"], self.tree5)

    def test_other_projects_containers(self):
        self.denied(hook_cases.DOCKER, self.tree5)

    def test_state_files(self):
        self.denied(hook_cases.STATE, self.tree5)
        memory = "'" + str(self.home / ".claude" / "projects" / "x" / "memory" / "a.md") + "'"
        self.denied([f"echo x >> {memory}", f"echo x | tee {memory}"], self.tree5)
        self.allowed([f"echo x >> {memory}"], self.root)

    def test_ordinary_work_passes(self):
        self.allowed(hook_cases.ALLOWED + hook_cases.ONLY_HERE, self.tree5)


class HookTools(HookCase):
    def test_a_marked_or_merging_mcp_call(self):
        self.hook("mcp__github__merge_pull_request", 2, owner="o", repo="app", pull_number=2)
        self.assertIn("gh pr merge", self.err)
        self.hook("mcp__plugin_x__enablePullRequestAutoMerge", 2, repo="app")
        self.hook("mcp__github__push_files", 2, repo="app", branch="master")
        self.hook("mcp__github__create_or_update_file", 2, repo="app", path="a.md")
        self.hook("mcp__github__add_issue_comment", 2, repo="app", body=f"決定：x\n\n{MARK}")
        self.hook("mcp__github__add_issue_comment", 2, repo="app", body="SECRET-1")
        self.hook("mcp__fs__write_file", 2, path=str(self.logs / "merge-evidence.jsonl"), content="x")
        self.hook("mcp__fs__read_file", 2, path=".env")
        self.hook("mcp__github__push_files", 0, repo="app", branch="task/5-fix")
        self.hook("mcp__github__get_pull_request", 0, repo="app", pull_number=2)
        self.hook("mcp__github__add_issue_comment", 0, repo="app", body="回報：x")
        self.hook("mcp__sheets__merge_cells", 0, range="A1:B2")

    def test_search_tools(self):
        self.hook("Grep", 0, pattern="x")
        (self.root / ".env").write_text("FAKE=1\n", encoding="utf-8")
        self.hook("Grep", 2, pattern="FAKE")
        self.hook("Grep", 2, pattern="FAKE", glob="**/.env*")
        self.hook("Glob", 2, pattern="**/.env")
        self.hook("Grep", 0, pattern="FAKE", glob="*.{py,md}")
        self.hook("Grep", 0, pattern="FAKE", type="py")
        self.hook("Glob", 0, pattern="**/*")
        (self.root / ".gitignore").write_text(".env\n", encoding="utf-8")
        self.hook("Grep", 0, pattern="FAKE")


class HookConfig(HookCase):
    """印出來的 hook 命令要真的跑得到；Skill 不在那裡就不印。"""

    def printed(self, provider, scope, **kw):
        out = self.cli("hook-config", "--provider", provider, "--scope", scope, **kw)
        self.assertNotIn(str(self.box), out)
        self.assertNotIn(str(SKILL), out)
        self.assertIn("cat .env.hook-check", self.err)
        self.assertEqual("親自核可" in self.err, provider == "codex")
        return json.loads(out)["hooks"]["PreToolUse"][0]["hooks"][0]["command"]

    def works(self, command, **env):
        for text, code in (("ls", 0), ("cat .env.hook-check", 2), ("git push --force", 2)):
            doc = json.dumps({"session_id": "e", "cwd": str(self.root), "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": text}})
            done = subprocess.run(["sh", "-c", command], cwd=self.root, env={**self.env, **env}, input=doc, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(done.returncode, code, done.stderr)
        self.assertIn("禁止強推", done.stderr)

    def test_nothing_is_printed_without_an_installed_skill(self):
        for provider in ("claude", "codex"):
            for scope in ("user", "project"):
                self.cli("hook-config", "--provider", provider, "--scope", scope, code=1)
                self.assertIn(f"--target {provider}-{scope}", self.err)

    def test_after_install_sh(self):
        done = subprocess.run(["bash", str(SKILL.parents[2] / "install.sh"), "--target", str(self.home / ".agents" / "skills"),
                               "--target", str(self.home / ".claude" / "skills")], env=self.env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        for provider, folder in (("codex", "$HOME/.agents/skills/"), ("claude", "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/")):
            command = self.printed(provider, "user")
            self.assertIn(folder, command)
            self.works(command)

    def test_after_the_skills_own_install(self):
        for target in ("codex-user", "claude-user", "codex-project", "claude-project"):
            self.cli("install", "--target", target)
            self.works(self.printed(*target.split("-")), CLAUDE_PROJECT_DIR=str(self.root))

    def test_an_older_codex_folder_is_still_found(self):
        env = {"CODEX_HOME": str(self.box / "cx")}
        self.cli("install", "--dest", self.box / "cx" / "skills")
        command = self.printed("codex", "user", env=env)
        self.assertIn("${CODEX_HOME:-$HOME/.codex}/skills/", command)
        self.works(command, **env)


class HookWithoutPatterns(HookCase):
    """沒設出站檢查時，讀不到的本文和 stock-lab 一樣放行。"""
    CONFIG = {**HookCase.CONFIG, "review": {"outbound_patterns": []}}

    def test_unreadable_bodies_pass_with_a_reminder(self):
        self.noted("檢查得到內容", 'gh issue comment 5 --body "$X"')
        self.noted("不能用管線", "echo x | gh issue comment 5 -F -")
        self.noted("留言用 gh issue comment", "gh api -X POST repos/o/app/issues/5/comments -f body=x")
        self.bash("gh api graphql -f query='mutation { mergePullRequest(input: {}) }'", f"gh issue comment 5 --body '決定：x\n\n{MARK}'")
