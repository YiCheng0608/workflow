"""events run：用假的 gh 與 orca 跑一輪；核對送了什麼、什麼時候不送、中斷與同時跑時的結果。"""

import json
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import time

from helper import NOW, SKILL
from test_snapshot_fetch import Base, alive

# 每次呼叫把 argv 記進 LOG.orca，照 ORCA_PLAN 的 read／send（terminal）或 show／send／wait（Chat）回應。
ORCA = f"#!{sys.executable}\n" + '''
import json, os, sys, time
kind = sys.argv[2]
with open(os.environ["LOG"] + ".orca", "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "at": time.time(), "pid": os.getpid()}) + "\\n")
reply = json.load(open(os.environ["ORCA_PLAN"]))[kind]
if reply.get("make"):
    open(reply["make"], "w").close()
if reply.get("write"):
    open(reply["write"][0], "w").write(reply["write"][1])
time.sleep(reply.get("sleep", 0))
print(reply["out"] if isinstance(reply["out"], str) else json.dumps(reply["out"]))
sys.exit(reply.get("exit", 0))
'''
# 改掉模組裡的秒數再照常跑命令列
DRIVE = ("import json, sys; sys.path.insert(0, sys.argv[1]); from devflow import cli, monitor; "
         "vars(monitor).update(json.loads(sys.argv[2])); sys.exit(cli.main(sys.argv[3:]))")
SENT = {"ok": True, "result": {"send": {"accepted": True}}}
AT_5, AT_11, AT_25 = (f"2026-12-28T10:{m}:00+08:00" for m in ("05", "11", "25"))
NOTICE = "有 2 個事件，請處理佇列。"  # 提問與名額提醒


def screen(*lines, **more):
    return {"ok": True, "result": {"terminal": {"status": "running", "source": "screen", "tail": list(lines) or ["❯"], "tailRows": [], **more}}}


def refused(code, message="", **data):
    return {"ok": False, "error": {"code": code, "message": message or code, "data": data}}


def answered(**send):
    return {"ok": True, "result": {"send": {"handle": "term_a", **send}}}


def observed(value, *stages):
    return answered(accepted=True, bytesWritten=9, prompt={"stages": ["input_accepted", *stages], "provider": "claude", "observation": value})


class Rounds(Base):
    CONFIG = {"governance_issue": 0, "dispatch": {"backend": "orca"}}

    def setUp(self):
        super().setUp()
        self.orca = self.write("bin/orca", ORCA)
        self.orca.chmod(0o755)
        self.plan = {"read": {"out": screen()}, "send": {"out": SENT}}
        self.secret = "提問：選 A 或 B？ $(touch pwned)"
        self.replies = {"issue list": {"out": [self.issue(5, comments=[self.comment(5, self.secret)])]},
                        "pr list --repo o/app --state open": {"out": []}, "pr list --repo o/app --state merged": {"out": []},
                        "run list": {"out": self.gh["runs"]}}

    def quiet(self):
        """GitHub 上沒有會叫醒人的事。"""
        self.replies["issue list"] = {"out": []}

    def oenv(self):
        return {**self.fenv(), "DEVFLOW_TOOL_ORCA": str(self.orca), "ORCA_PLAN": str(self.write("orca.json", self.plan))}

    def run_(self, now=NOW, code=0, **patch):
        if not patch:
            return self.cli("events", "run", now=now, code=code, env=self.oenv())
        with self.start_run(now, **patch) as proc:
            out = proc.communicate(timeout=60)[0]
        self.assertEqual(proc.returncode, code, out)
        return out

    def start_run(self, now=NOW, **patch):
        proc = subprocess.Popen([sys.executable, "-B", "-c", DRIVE, str(SKILL / "scripts"), json.dumps(patch), "--now", now, "events", "run"],
                                cwd=self.root, env={**self.env, **self.oenv()}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        return proc

    def orca_calls(self, kind=None):
        f = self.box / "gh.log.orca"
        rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
        return [r for r in rows if kind in (None, r["argv"][1])]

    def sent(self):
        return len(self.orca_calls("send"))

    def wakes(self):
        return [r for r in self.lines("events.jsonl") if r["type"] == "wake"]

    def kinds(self):
        return [r["kind"] for r in self.lines("events.jsonl") if r["type"] == "event"]

    def wait_for(self, ready):
        end = time.monotonic() + 20
        while not ready() and time.monotonic() < end:
            time.sleep(0.05)
        self.assertTrue(ready())


class OneRound(Rounds):
    def test_a_round_fetches_records_reads_the_screen_sends_and_notes_it(self):
        out = self.run_()
        self.assertTrue((self.logs / "snapshot.json").is_file())
        self.assertEqual([c["argv"] for c in self.orca_calls()], [
            ["terminal", "read", "--terminal", "term_a", "--screen", "--json"],
            ["terminal", "send", "--terminal", "term_a", "--text", NOTICE, "--enter", "--wait-submit", "30", "--json"]])
        self.assertGreater(self.orca_calls()[0]["at"], max(c["at"] for c in self.calls()))
        last = self.wakes()[-1]
        self.assertEqual((last["ok"], last["upto"]), (True, 2))
        self.assertIn("已通知到 seq 2", out)
        # 同一事件不再送；手動的 poll 看到同一個判定
        for now in (AT_5, AT_25):
            self.assertIn("還沒通知 0", self.run_(now))
        self.assertNotIn("喚醒統籌", self.cli("events", "poll", now=AT_25))
        self.assertEqual(self.sent(), 1)

    def test_only_the_fixed_notice_leaves_the_machine(self):
        out = self.run_()
        self.assertNotIn("選 A", out + json.dumps([c["argv"] for c in self.orca_calls()], ensure_ascii=False))
        self.assertEqual(list(self.box.rglob("pwned")), [])

    def test_a_new_event_wakes_again(self):
        self.run_()
        self.replies["issue list"]["out"][0]["comments"].append(self.comment(5, "提問：另一個？"))
        self.run_(AT_5)
        self.assertEqual(self.orca_calls("send")[-1]["argv"][5], "有 3 個事件，請處理佇列。")

    def test_nothing_urgent_waits_for_the_batch(self):
        self.replies["issue list"] = {"out": [self.issue(5, comments=[self.comment(5, "回報：好了")])]}
        self.assertIn("還不用喚醒", self.run_())
        self.assertEqual(self.orca_calls(), [])
        self.run_(AT_25)
        self.assertEqual(self.sent(), 1)

    def test_a_newer_snapshot_from_a_manual_fetch_is_kept_and_used(self):
        self.quiet()
        self.cli("snapshot", "import", "--issues", self.write("new.json", [self.issue(5, comments=[self.comment(5, "提問：？")])]),
                 "--prs", self.write("p.json", []), "--fetched-at", "2026-12-28T02:00:30Z", now="2026-12-28T10:00:31+08:00")
        kept = self.file.read_bytes()
        self.assertIn("現有的快照較新", self.run_())
        self.assertEqual(self.file.read_bytes(), kept)
        self.assertEqual(self.sent(), 1)


    def test_a_busy_coordinator_is_sent_to(self):
        self.plan = {"read": {"out": screen("✻ Working… (12s · esc to interrupt)", "❯")}, "send": {"out": observed("supported")}}  # 排在佇列，還沒開始回合
        self.assertIn("已送出", self.run_())
        self.assertIn("還沒通知 0", self.run_(AT_11))
        self.assertEqual(self.sent(), 1)

    def test_an_old_heartbeat_is_still_sent_to(self):
        later = "2026-12-31T10:00:00+08:00"
        self.assertIn("心跳過期", self.cli("coordinator", "status", now=later, code=1))
        self.run_()
        self.replies["issue list"]["out"][0]["comments"].append(self.comment(5, "提問：另一個？"))
        self.run_(later)
        self.assertEqual([c["argv"][3] for c in self.orca_calls("send")], ["term_a", "term_a"])


class NotSending(Rounds):
    CASES = {
        "確認框": ({"out": screen("Do you want to proceed?", "❯ 1. Yes")}, "只有使用者能選"),
        "新版信任框": ({"out": screen("enter to confirm · esc to cancel")}, "只有使用者能選"),
        "草稿": ({"out": screen(draft="我打到一半")}, "還沒送出的文字"),
        "沒有算出畫面": ({"out": screen(source="screen-unavailable")}, "讀不到"),
        "空畫面": ({"out": screen("")}, "沒有字"),
        "terminal 結束": ({"out": screen(status="exited", source="screen-unavailable")}, "已經結束"),
        "terminal 不在": ({"out": refused("terminal_not_found"), "exit": 1}, "terminal_not_found"),
        "不是 JSON": ({"out": "壞了", "exit": 1}, "沒有印出 JSON"),
        "格式不認得": ({"out": {"ok": True, "result": [1]}}, "讀不到"),
    }

    def test_nothing_is_sent_when_the_screen_does_not_allow_it(self):
        for i, (name, (reply, reason)) in enumerate(self.CASES.items()):
            with self.subTest(name):
                self.plan["read"] = reply
                out = self.run_(code=3)
                self.assertIn(reason, out)
                self.assertIn(NOTICE, out)
                self.assertNotIn("我打到一半", out)
                last = self.wakes()[-1]
                self.assertEqual((last["ok"], last.get("unsure")), (False, None))
                self.assertIn(reason, last["detail"])
        self.assertEqual(self.sent(), 0)
        self.plan["read"] = {"out": screen()}
        self.run_()  # 急件每一輪都再看一次畫面，能送就送
        self.assertEqual(self.sent(), 1)

    def test_a_hung_read_is_ended_and_not_sent(self):
        self.plan["read"]["sleep"] = 60
        began = time.monotonic()
        self.assertIn("超過 1 秒", self.run_(code=3, READ_SECONDS=1))
        self.assertLess(time.monotonic() - began, 30)
        self.assertFalse(any(alive(c["pid"]) for c in self.orca_calls()))
        self.assertEqual((self.sent(), self.wakes()[-1]["ok"]), (0, False))

    def test_a_failed_wake_waits_for_the_retry_minutes(self):
        self.replies["issue list"] = {"out": [self.issue(5, comments=[self.comment(5, "決定：x", by="OWNER")])]}  # 立即，不是急件
        self.plan["read"] = {"out": screen("Do you want to proceed?")}
        self.run_(code=3)
        self.plan["read"] = {"out": screen()}
        self.assertIn("還不用喚醒", self.run_(AT_5))
        self.assertEqual(self.sent(), 0)
        self.run_(AT_11)
        self.assertEqual(self.sent(), 1)

    def test_failing_again_and_again_asks_for_the_user(self):
        self.plan["read"] = {"out": screen(draft="T")}
        self.assertNotIn("待使用者", self.run_(code=3))
        self.assertIn("連續 2 次沒有送成", self.run_(AT_5, code=3))

    def test_only_what_is_still_waiting_counts_as_failing(self):
        self.plan["read"] = {"out": screen(draft="T")}
        self.run_(code=3)
        self.cli("events", "list", now=AT_5)
        self.cli("events", "done", 2, now=AT_5)
        self.replies["issue list"]["out"][0]["comments"].append(self.comment(5, "提問：另一個？"))
        self.assertNotIn("待使用者", self.run_(AT_11, code=3))
        self.assertIn(f"從 {self.wakes()[-1]['at']} 起連續 2 次", self.run_(AT_25, code=3))

    def test_the_coordinator_changes_while_the_screen_is_read(self):
        beat = self.logs / "coordinator-heartbeat.json"
        doc = json.loads(beat.read_text(encoding="utf-8"))
        marker = self.logs / f"handoff-{doc['session_id']}.json"
        self.plan["read"]["make"] = str(marker)
        self.assertIn("剛開始換手", self.run_(code=3))
        marker.unlink()
        self.plan["read"] = {"out": screen(), "write": [str(beat), json.dumps({**doc, "terminal_handle": "term_b"})]}
        self.assertIn("剛換了 terminal", self.run_(AT_5, code=3))
        self.assertEqual((self.sent(), self.wakes()[-1]["ok"], self.wakes()[-1].get("unsure")), (0, False, None))
        self.plan["read"] = {"out": screen()}
        self.run_(AT_11)
        self.assertEqual([c["argv"][3] for c in self.orca_calls("send")], ["term_b"])

    def test_a_notice_that_cannot_be_put_together(self):
        f = self.root / ".devflow" / "workflow.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        for text in ("有 {n} 個", "有 {} 個", "有 {count 個", "{count.x}"):
            with self.subTest(text):
                f.write_text(json.dumps({**data, "text": {**data.get("text", {}), "wake_notice": text}}), encoding="utf-8")
                self.cli("events", "run", code=2, env=self.oenv())
                self.assertIn("text.wake_notice", self.err)
                self.assertNotIn("Traceback", self.err)
        self.assertEqual((self.orca_calls(), self.wakes()), ([], []))

    def test_no_coordinator(self):
        (self.logs / "coordinator-heartbeat.json").unlink()
        self.assertIn("沒有統籌心跳，不送", self.run_(code=3))
        self.assertEqual((self.orca_calls(), self.wakes()), ([], []))
        self.assertIn("請開統籌", self.run_("2026-12-28T11:30:00+08:00", code=3))

    def test_a_coordinator_that_is_handing_off_is_left_alone(self):
        self.snap()
        self.cli("coordinator", "handoff")
        self.assertIn("正在換手", self.run_(code=3))
        self.assertEqual((self.orca_calls(), self.wakes()), ([], []))

    def test_a_handle_that_reads_as_an_option_is_never_used(self):
        self.cli("coordinator", "beat", "--terminal=--all;x")
        self.assertIn("handle 不對", self.run_(code=3))
        self.assertEqual((self.orca_calls(), self.wakes()[-1]["ok"]), ([], False))

    def test_no_orca_on_the_path(self):
        env = {k: v for k, v in self.oenv().items() if k != "DEVFLOW_TOOL_ORCA"}
        out = self.cli("events", "run", code=3, env={**env, "PATH": "/usr/bin:/bin"})
        self.assertIn("找不到 orca", out)
        self.assertIn(NOTICE, out)
        self.assertFalse(self.wakes()[-1]["ok"])


class WithoutOrca(Rounds):
    CONFIG = {"governance_issue": 0}

    def test_the_notice_is_only_printed(self):
        for now in (NOW, AT_5):
            out = self.run_(now)
            self.assertIn(NOTICE, out)
            self.assertIn("沒有記成已喚醒", out)
        self.assertEqual((self.orca_calls(), self.wakes()), ([], []))
        self.cli("events", "woke", now=AT_5)
        self.assertIn("還沒通知 0", self.run_(AT_11))


class Unsure(Rounds):
    """送了但不知道結果：先不重送，過了重試時間還沒處理才再送。"""

    def check_held_then_sent_again(self):
        self.assertEqual((self.sent(), self.wakes()[-1]["unsure"]), (1, True))
        self.plan["send"] = {"out": SENT}
        self.assertIn("結果不明", self.run_(AT_5))
        self.assertNotIn("喚醒統籌", self.cli("events", "poll", now=AT_5))
        self.assertEqual(self.sent(), 1)
        self.run_(AT_11)
        self.assertEqual((self.sent(), self.wakes()[-1]["ok"]), (2, True))

    def test_an_answer_that_does_not_say(self):
        for reply in ({"out": "", "exit": 1}, {"out": refused("runtime_timeout"), "exit": 1},
                      # 收下了但沒有回條，和「不支援」是同一個代碼
                      {"out": refused("incompatible_runtime", "accepted input without a receipt", deliveryOutcome="unknown", effectsApplied=False), "exit": 1},
                      {"out": answered()}, {"out": {"ok": True, "result": None}}, {"out": answered(accepted="yes", bytesWritten=0)},
                      {"out": answered(accepted=False)}, {"out": answered(accepted=False, bytesWritten=4)},
                      {"out": answered(accepted=False, bytesWritten=0, writeSettlement={"outcome": "unverifiable", "reason": "partial_write"}), "exit": 1},
                      {"out": answered(accepted=True, bytesWritten=9, writeSettlement={"outcome": "unverifiable"})},
                      {"out": answered(accepted=True, bytesWritten=9, writeSettlement={})},
                      {"out": observed("permission")}, {"out": observed("incarnation_replaced")}):
            with self.subTest(reply):
                (self.logs / "events.jsonl").unlink(missing_ok=True)
                (self.box / "gh.log.orca").unlink(missing_ok=True)
                self.plan["send"] = reply
                self.assertIn("不確定有沒有送到", self.run_(code=3))
                self.check_held_then_sent_again()

    def test_a_hung_send(self):
        self.plan["send"]["sleep"] = 60
        self.run_(code=3, SEND_SECONDS=1)
        self.check_held_then_sent_again()

    def test_being_ended_while_sending(self):
        for number in (signal.SIGTERM, signal.SIGKILL):
            with self.subTest(number):
                (self.logs / "events.jsonl").unlink(missing_ok=True)
                (self.box / "gh.log.orca").unlink(missing_ok=True)
                self.plan["send"] = {"out": SENT, "sleep": 60}
                proc = self.start_run()
                self.wait_for(self.sent)
                proc.send_signal(number)
                proc.wait(20)
                if number == signal.SIGTERM:
                    self.assertFalse(alive(self.orca_calls("send")[0]["pid"]))
                else:
                    subprocess.run(["kill", "-9", str(self.orca_calls("send")[0]["pid"])])
                self.check_held_then_sent_again()

    def test_sent_but_the_result_could_not_be_written(self):
        lock = self.logs / ".events.lock"
        self.plan["send"]["make"] = str(lock)  # 送出的同時佇列被別人鎖住
        out = self.run_(code=3)
        self.assertIn("已送出", out)
        self.assertIn("沒有記下來", out)
        lock.unlink()
        self.check_held_then_sent_again()

    def test_what_comes_after_the_unsure_one_is_not_held(self):
        self.plan["send"] = {"out": "", "exit": 1}
        self.run_(code=3)
        self.replies["issue list"]["out"][0]["comments"].append(self.comment(5, "提問：另一個？"))
        self.run_(AT_5, code=3)
        self.assertEqual(self.sent(), 2)

    def test_a_refused_send_is_a_plain_failure(self):
        for code, data in (("agent_prompt_blocked", {}), ("terminal_not_writable", {"effectsApplied": False}), ("runtime_unavailable", {"requestSent": False}),
                           ("incompatible_runtime", {"message": "This Orca host does not support --wait-submit. No input was sent; update Orca"})):
            with self.subTest(code):
                self.plan["send"] = {"out": refused(code, **data), "exit": 1}
                self.assertIn("喚醒失敗已記", self.run_(code=3))
                self.assertNotIn("unsure", self.wakes()[-1])

    def test_not_accepted_is_not_sent_and_is_tried_again(self):
        """Orca 拒收時 ok 仍是 true。"""
        for more, said in (({}, "沒有說明原因"), ({"refusedReason": "permission"}, "只有使用者能選"), ({"refusedReason": "SECRET text"}, "沒有說明原因"),
                           ({"writeSettlement": {"outcome": "refused", "reason": "SECRET"}}, "沒有說明原因")):
            with self.subTest(more):
                (self.logs / "events.jsonl").unlink(missing_ok=True)
                (self.box / "gh.log.orca").unlink(missing_ok=True)
                self.plan["send"] = {"out": answered(accepted=False, bytesWritten=0, **more), "exit": 1}
                out = self.run_(code=3)
                self.assertIn(said, out)
                self.assertNotIn("SECRET", out + json.dumps(self.wakes()))
                self.assertEqual((self.wakes()[-1]["ok"], self.wakes()[-1].get("unsure")), (False, None))
                self.plan["send"] = {"out": SENT}
                self.assertIn("已送出", self.run_(AT_11))
                self.assertEqual(self.sent(), 2)

    def test_unsure_again_and_again_asks_for_the_user(self):
        self.plan["send"] = {"out": refused("runtime_timeout"), "exit": 1}
        self.assertNotIn("待使用者", self.run_(code=3))
        self.assertIn("連續 2 次沒有送成或結果不明", self.run_(AT_11, code=3))


class Together(Rounds):
    def test_two_rounds_at_once(self):
        self.replies["issue list"]["sleep"] = 3
        first = self.start_run()
        self.wait_for(lambda: self.log.exists() and self.calls())
        out = self.run_()
        self.assertRegex(out, r"另一輪還在跑（pid \d+，.* 開始），這次什麼都不做")
        self.assertIsNone(first.poll())
        self.assertEqual(first.wait(30), 0)
        self.assertEqual((self.sent(), len(self.calls())), (1, len(self.replies)))

    def test_a_killed_round_does_not_block_the_next(self):
        self.replies["issue list"]["sleep"] = 8
        first = self.start_run()
        self.wait_for(lambda: self.log.exists() and self.calls())
        first.kill()
        first.wait(20)
        del self.replies["issue list"]["sleep"]
        self.run_()
        self.assertEqual(self.sent(), 1)

    def test_a_round_has_a_total_limit(self):
        self.plan["read"]["sleep"] = 60
        f = self.root / ".devflow" / "workflow.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**data, "monitor": {"round_seconds": 30}}), encoding="utf-8")
        self.cli("events", "run", code=2, env=self.oenv())
        self.assertIn("round_seconds 至少", self.err)
        f.write_text(json.dumps({**data, "monitor": {"round_seconds": 6}}), encoding="utf-8")
        began = time.monotonic()
        out = self.run_(code=3, RESERVE=-9, READ_SECONDS=40, SEND_SECONDS=-39)
        self.assertIn("超過 6 秒，中止", out)
        self.assertLess(time.monotonic() - began, 30)
        self.assertFalse(any(alive(c["pid"]) for c in self.orca_calls()))
        self.assertEqual(self.sent(), 0)


class Offline(Rounds):
    def test_local_promises_and_sessions_still_count(self):
        pr = self.pr(9, "task/5-fix", "a" * 40)
        self.replies["pr list --repo o/app --state open"] = {"out": [pr]}
        self.run_()
        before, state = self.file.read_bytes(), json.loads((self.logs / "events-state.json").read_text(encoding="utf-8"))
        seen = self.kinds()
        self.assertIn("pr_opened", seen)
        self.cli("commit", "add", "--url", "https://github.com/o/app/issues/5#issuecomment-1", "--due", "2026-12-28T10:03+08:00", "--text", "讀回")
        self.cli("events", "session", "--issue", 5, "--state", "failed", "--session", "eng-1", now=AT_5)
        self.replies["issue list"] = {"exit": 1, "err": "HTTP 502"}
        self.replies["pr list --repo o/app --state open"] = {"out": []}
        out = self.run_(AT_5, code=3)  # 舊快照只有 5 分鐘，仍在有效時間內
        self.assertIn("HTTP 502", out)
        self.assertIn("不用舊快照判定", out)
        self.assertEqual(sorted(self.kinds()[len(seen):]), ["commitment_due", "engineer_failed"])
        self.assertEqual(self.sent(), 2)
        self.assertEqual(self.file.read_bytes(), before)
        after = json.loads((self.logs / "events-state.json").read_text(encoding="utf-8"))
        self.assertEqual({**after, "polled_at": ""}, {**state, "polled_at": ""})
        self.replies["issue list"] = {"out": []}
        self.run_(AT_11)
        self.assertIn("pr_gone", self.kinds())  # 讀得到之後才說不見了

    def test_the_first_round_ever(self):
        self.replies["issue list"] = {"exit": 1, "err": "HTTP 502"}
        self.assertIn("新事件 0", self.run_(code=3))
        self.assertFalse(self.file.exists())


class Draft(Rounds):
    """手動送字前的檢查也看草稿。"""

    def test_a_draft_blocks_every_manual_way_to_send(self):
        draft, plain = self.write("d.json", screen(draft="我打到一半")), self.write("p.json", screen())
        url = "https://github.com/o/app/issues/5#issuecomment-1"
        self.snap()
        self.cli("notify", "--url", url, "--terminal", "term_b", "--screen-file", draft, code=1)
        self.assertIn("還沒送出的文字", self.err)
        self.assertNotIn("我打到一半", self.err)
        self.assertIn("orca terminal send", self.cli("notify", "--url", url, "--terminal", "term_b", "--screen-file", plain))
        from devflow.dispatch import record_path
        record = record_path(self.logs, 5)
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text("{}", encoding="utf-8")
        send = ("dispatch-send", 5, "--task-file", self.task_file(), "--terminal", "term_b", "--screen-file")
        self.cli(*send, draft, code=1)
        self.assertIn("還沒送出的文字", self.err)
        self.assertIn("orca terminal send", self.cli(*send, plain))
        self.assertIn("還沒送出的文字", self.cli("events", "woke", "--screen-file", draft, code=1))
        self.cli("events", "woke", "--screen-file", plain)
        for blank in ("", "  ", None):
            self.cli("events", "woke", "--screen-file", self.write("b.json", screen(draft=blank)))


CHAT, OTHER = "orca_session_id:11111111-2222-4333-8444-555555555555", "orca_session_id:99999999-2222-4333-8444-555555555555"
REQUEST = "64dace26-6169-4b08-b0a1-8e59d703ee48"


def status(state="done", main="done", handle=CHAT, kind="chat", **more):
    """orca agent show --json；欄位照 Orca 1.4.323 的實際輸出。"""
    place = {"kind": kind, "state": state, **({"mainAgentState": main} if main else {}), "lastAssistantMessage": "SECRET 對話"}
    return {"ok": True, "result": {"orcaSessionId": handle.split(":")[1], "kind": kind, "places": [place], **more}}


def taken(handle=CHAT, delivery="admitted_submitted", request=REQUEST):
    return {"ok": True, "result": {"status": "accepted", "receipt": {"kind": "chat", "orcaSessionId": handle.split(":")[1], "requestId": request, "delivery": delivery}}}


def followed(value, **more):
    return {"ok": True, "result": {"requestId": REQUEST, "status": value, **more}}


class ChatRounds(Rounds):
    def setUp(self):
        super().setUp()
        self.cli("coordinator", "beat", "--terminal", CHAT)
        self.plan = {"show": {"out": status()}, "send": {"out": taken()}, "wait": {"out": followed("timed_out", stage="turn_running"), "exit": 2}}

    def again(self):
        (self.logs / "events.jsonl").unlink(missing_ok=True)
        (self.box / "gh.log.orca").unlink(missing_ok=True)


class Chat(ChatRounds):
    """統籌在 Orca Chat 裡。"""

    def test_a_round_checks_the_chat_sends_the_notice_and_notes_it(self):
        out = self.run_()
        self.assertEqual([c["argv"] for c in self.orca_calls()], [
            ["agent", "show", "--id", CHAT, "--json"], ["agent", "send", "--id", CHAT, "--text", NOTICE, "--json"],
            ["agent", "wait", "--request-id", REQUEST, "--timeout", "10", "--json"]])
        self.assertIn("回合已開始", out)
        self.assertNotIn("SECRET", out)
        self.assertNotIn("選 A", out + json.dumps([c["argv"] for c in self.orca_calls()], ensure_ascii=False))
        last = self.wakes()[-1]
        self.assertEqual((last["ok"], last["upto"], last["request"], last["to"]), (True, 2, REQUEST, CHAT))
        # 已通知不等於已處理：不重送，但還在佇列，標了 done 才離開
        for now in (AT_5, AT_25):
            self.assertIn("未處理 2、還沒通知 0", self.run_(now))
        self.assertIn("選 A", self.cli("events", "list", now=AT_25))
        self.cli("events", "done", 2, now=AT_25)
        self.assertIn("未處理 0", self.run_(AT_25))
        self.assertEqual(self.sent(), 1)

    def test_two_rounds_at_once(self):
        self.replies["issue list"]["sleep"] = 3
        first = self.start_run()
        self.wait_for(lambda: self.log.exists() and self.calls())
        self.assertIn("另一輪還在跑", self.run_())
        self.assertEqual(first.wait(30), 0)
        self.assertEqual(self.sent(), 1)

    def test_a_chat_in_a_turn_is_left_to_the_next_round(self):
        for shown in (status("working", "working"), status("working", None), status("done", "working")):
            self.plan["show"] = {"out": shown}
            out = self.run_(code=3)
            self.assertIn("正在回合中，這一輪不送", out)
            self.assertNotIn("待使用者", out)
        self.assertEqual((self.sent(), self.wakes()), (0, []))  # 不是失敗，不等重試時間
        self.plan["show"] = {"out": status("working", "done", workingMode="monitoring")}  # 只剩背景工作
        self.assertIn("已送出", self.run_())

    def test_the_coordinator_changes_while_the_chat_is_checked(self):
        beat = self.logs / "coordinator-heartbeat.json"
        doc = json.loads(beat.read_text(encoding="utf-8"))
        marker = self.logs / f"handoff-{doc['session_id']}.json"
        self.plan["show"]["make"] = str(marker)
        self.assertIn("剛開始換手", self.run_(code=3))
        self.assertIn("正在換手", self.run_(AT_5, code=3))
        marker.unlink()
        self.plan["show"] = {"out": status(), "write": [str(beat), json.dumps({**doc, "terminal_handle": OTHER})]}
        self.assertIn("剛換了", self.run_(AT_5, code=3))
        self.assertEqual(self.sent(), 0)
        self.plan.update(show={"out": status(handle=OTHER)}, send={"out": taken(OTHER)})
        self.run_(AT_11)
        self.assertEqual([c["argv"][3] for c in self.orca_calls("send")], [OTHER])

    def test_a_hung_check_is_ended_and_not_sent(self):
        self.plan["show"]["sleep"] = 60
        self.assertIn("超過 1 秒", self.run_(code=3, READ_SECONDS=1))
        self.assertFalse(any(alive(c["pid"]) for c in self.orca_calls()))
        self.assertEqual((self.sent(), self.wakes()[-1]["ok"]), (0, False))

    def test_a_failed_wake_waits_for_the_retry_minutes(self):
        self.replies["issue list"] = {"out": [self.issue(5, comments=[self.comment(5, "決定：x", by="OWNER")])]}  # 立即，不是急件
        self.plan["show"] = {"out": status("waiting", "waiting")}
        self.run_(code=3)
        self.plan["show"] = {"out": status()}
        self.assertIn("還不用喚醒", self.run_(AT_5))
        self.run_(AT_11)
        self.assertEqual(self.sent(), 1)

    def test_no_orca_or_no_backend(self):
        env = {k: v for k, v in self.oenv().items() if k != "DEVFLOW_TOOL_ORCA"}
        self.assertIn("找不到 orca", self.cli("events", "run", code=3, env={**env, "PATH": "/usr/bin:/bin"}))
        self.again()
        f = self.root / ".devflow" / "workflow.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**data, "dispatch": {**data["dispatch"], "backend": "git"}}), encoding="utf-8")
        out = self.run_()
        self.assertIn(f"在 Chat {CHAT}", out)
        self.assertIn("沒有記成已喚醒", out)
        self.assertEqual((self.orca_calls(), self.wakes()), ([], []))

    def test_github_cannot_be_read(self):
        self.cli("events", "session", "--issue", 5, "--state", "failed", "--session", "eng-1")
        self.replies["issue list"] = {"exit": 1, "err": "HTTP 502"}
        self.assertIn("已送出", self.run_(code=3))


class ChatNotSending(ChatRounds):
    CASES = {
        "等核可": (status("blocked", "blocked"), "只有使用者能處理"),
        "等回答": (status("waiting", "waiting"), "只有使用者能處理"),
        "背景的代理在等": (status("waiting", "done"), "只有使用者能處理"),
        "狀態不認得": (status("paused", "paused"), "狀態不認得"),
        "主對話的狀態不認得": (status("working", "sleeping"), "狀態不認得"),
        "沒有狀態": (status(None, None), "狀態不認得"),
        "分頁關了": (status(places=[]), "沒有這個 Chat 的狀態"),
        "缺欄位": ({"ok": True, "result": {"kind": "chat"}}, "格式不認得"),
        "沒有 ok": ({"result": status()["result"]}, "讀不到 Chat 的狀態"),
        "不是 Chat": (status(kind="terminal"), "不是 Chat"),
        "另一個 Chat": (status(handle=OTHER), "另一個 Chat"),
        "對象不存在": (refused("agent_unknown", effectsApplied=False), "這台 Orca 沒有這個 Chat"),
        "舊版 Orca": (refused("invalid_argument", "Unknown command: agent show"), "沒有 agent show 命令"),
        "Orca 沒開": (refused("runtime_unavailable"), "runtime_unavailable"),
        "不是 JSON": ("壞了", "沒有印出 JSON"),
    }

    def check(self, names):
        for name in names:
            with self.subTest(name):
                shown, reason = self.CASES[name]
                self.again()
                self.plan["show"] = {"out": shown}
                out = self.run_(code=3)
                self.assertIn(reason, out)
                self.assertNotIn("SECRET", out)
                last = self.wakes()[-1]
                self.assertEqual((self.sent(), last["ok"], last.get("unsure")), (0, False, None))
                self.assertIn(reason, last["detail"])
                self.assertIn("未處理 2 個", self.cli("events", "list"))

    def test_nothing_is_sent_when_a_person_is_needed_or_the_state_is_unknown(self):
        self.check(list(self.CASES)[:7])

    def test_nothing_is_sent_when_the_chat_cannot_be_confirmed(self):
        self.check(list(self.CASES)[7:])


class ChatResult(ChatRounds):
    """收下、沒送、不明各自怎麼記。"""

    def outcome(self, send=None, wait=None, code=0):
        self.again()
        self.plan["send"] = {"out": taken() if send is None else send}
        self.plan["wait"] = {"out": wait or followed("timed_out", stage="turn_running")}
        out = self.run_(code=code)
        self.assertEqual(self.sent(), 1)
        return out, self.wakes()[-1]

    def test_taken(self):
        for wait, said in ((followed("done", outcome="success"), "回合已結束"), (followed("done", outcome="failure"), "沒有成功結束"),
                           (refused("incompatible_runtime"), "查不了回合")):
            with self.subTest(said):
                out, last = self.outcome(wait=wait)
                self.assertIn(said, out)
                self.assertTrue(last["ok"])

    def test_not_sent(self):
        for send, wait in ((refused("agent_unavailable", "Agent x runs on another host. Nothing was sent."), None), (refused("agent_unknown", effectsApplied=False), None),
                           (refused("invalid_argument", "Unknown command: agent send"), None), (None, followed("refused", reason="rejected_before_turn"))):
            with self.subTest(send=send, wait=wait):
                out, last = self.outcome(send, wait, code=3)
                self.assertIn("喚醒失敗已記", out)
                self.assertEqual((last["ok"], last.get("unsure")), (False, None))
        self.plan["wait"] = {"out": followed("done", outcome="success")}
        self.run_(AT_11)
        self.assertEqual(self.sent(), 2)

    def test_unsure(self):
        for send, wait in ((refused("operation_unknown", "may already have reached the chat", requestId=REQUEST, effectsApplied=False), None), (refused("runtime_timeout"), None), (None, followed("timed_out", stage="queued")), (None, followed("timed_out", stage="submitted")),
                           (None, followed("unproven", reason="unread")), (None, refused("runtime_unavailable")), (None, "壞了"), ({"ok": True, "result": {"status": "queued?"}}, None), (taken(OTHER), None), ("", None), (None, followed("unproven", reason="unattributed")), (None, followed("fenced"))):
            with self.subTest(send=send, wait=wait):
                out, last = self.outcome(send, wait, code=3)
                self.assertIn("不確定有沒有送到", out)
                self.assertEqual((last["ok"], last["unsure"]), (False, True))
        self.assertIn("結果不明", self.run_(AT_5))
        self.assertEqual(self.sent(), 1)

    def test_an_unsure_one_is_looked_up_before_sending_again(self):
        lost = refused("runtime_unavailable", "The message may have been accepted.", orchestrationRequestId=REQUEST)
        self.outcome(lost, code=3)
        self.plan.update(send={"out": taken()}, wait={"out": followed("done", outcome="success")})
        self.assertIn("其實已收下", self.run_(AT_11))
        self.assertEqual((self.sent(), self.wakes()[-1]["ok"], self.wakes()[-1]["upto"]), (1, True, 2))
        self.assertIn("還沒通知 0", self.run_(AT_25))
        # 查不到就照重試設定再送一次；這之間新來的事件不受影響
        for found in (followed("unproven", reason="admission_unknown"), followed("refused")):
            self.outcome(lost, found, code=3)
            self.plan.update(send={"out": taken()})
            self.run_(AT_11, code=3)
            self.assertEqual(self.sent(), 2)

    def test_the_request_is_kept_when_the_round_ends_while_waiting_for_the_turn(self):
        self.plan["wait"]["sleep"] = 60
        proc = self.start_run()
        self.wait_for(lambda: self.orca_calls("wait"))
        proc.kill()
        proc.wait(20)
        subprocess.run(["kill", "-9", str(self.orca_calls("wait")[0]["pid"])])
        self.assertEqual((self.wakes()[-1]["unsure"], self.wakes()[-1].get("request"), self.wakes()[-1].get("to")), (True, REQUEST, CHAT))
        self.plan["wait"] = {"out": followed("done", outcome="success")}
        self.assertIn("補記到 seq 2", self.run_(AT_11))
        self.assertEqual(self.sent(), 1)

    def test_nothing_is_sent_again_while_the_last_one_has_no_answer(self):
        for waiting in (followed("unproven", reason="unread"), refused("runtime_unavailable"), followed("timed_out", stage="queued"), followed("timed_out", stage="submitted")):
            with self.subTest(waiting):
                self.outcome(wait=waiting, code=3)
                for now in (AT_11, AT_25):
                    out = self.run_(now, code=3)
                    self.assertIn("同一批不重送", out)
                    self.assertIn("待使用者", out)
                self.assertEqual(self.sent(), 1)
                self.assertEqual(self.orca_calls("wait")[-1]["argv"][-2], "5")
                self.plan["wait"] = {"out": followed("done", outcome="success")}
                self.assertIn("補記到 seq 2", self.run_(AT_25))
                self.assertEqual(self.sent(), 1)

    def test_new_events_are_told_while_the_last_one_has_no_answer(self):
        for waiting in (followed("timed_out", stage="queued"), followed("unproven", reason="unread")):
            with self.subTest(waiting):
                self.replies["issue list"]["out"][0]["comments"] = [self.comment(5, self.secret)]
                self.outcome(wait=waiting, code=3)
                for nth, now in enumerate((AT_5, AT_11, AT_25), 2):  # 重試時間內外都一樣
                    self.replies["issue list"]["out"][0]["comments"].append(self.comment(5, f"提問：第 {nth} 個？"))
                    self.run_(now, code=3)
                    self.assertEqual(self.sent(), nth)
                self.replies["issue list"]["out"][0]["comments"].append(self.comment(5, "回報：好了"))  # 不急的，還沒到搭下一次的時間
                self.assertIn("同一批不重送", self.run_("2026-12-28T10:36:00+08:00", code=3))
                self.assertEqual(self.sent(), 4)

    def test_the_request_is_written_after_the_turn_when_it_could_not_be_before(self):
        lock = self.logs / ".events.lock"
        self.plan["send"]["make"] = str(lock)  # 收下的同時佇列被別人鎖住
        self.plan["wait"] = {"out": followed("timed_out", stage="queued"), "sleep": 3}
        proc = self.start_run()
        self.wait_for(lambda: self.orca_calls("wait"))
        lock.unlink()
        out = proc.communicate(timeout=60)[0]
        self.assertIn("沒有記下來", out)
        self.assertIn("就先查這一次", out)
        self.assertEqual(self.wakes()[-1]["request"], REQUEST)

    def test_a_request_that_is_never_written_is_not_promised(self):
        lock = self.logs / ".events.lock"
        self.plan["send"]["make"] = str(lock)
        self.plan["wait"] = {"out": followed("timed_out", stage="queued")}
        out = self.run_(code=2)  # 佇列一直被鎖住，最後也讀不了連續次數
        lock.unlink()
        self.assertIn("之後還沒處理會再送一次", out)
        self.assertNotIn("request", self.wakes()[-1])

    def test_a_later_failure_does_not_hide_the_unsettled_request(self):
        self.outcome(refused("runtime_unavailable", orchestrationRequestId=REQUEST), code=3)
        self.plan.update(show={"out": status("waiting", "waiting")}, wait={"out": followed("unproven", reason="unread")})
        self.assertIn("喚醒失敗已記", self.run_(AT_11, code=3))
        self.plan.update(show={"out": status()}, wait={"out": followed("done", outcome="success")})
        self.assertIn("補記到 seq 2", self.run_(AT_25))
        self.assertEqual(self.sent(), 1)

    def test_a_new_event_is_told_after_the_unsure_one_is_settled(self):
        self.outcome(refused("runtime_unavailable", orchestrationRequestId=REQUEST), code=3)
        self.replies["issue list"]["out"][0]["comments"].append(self.comment(5, "提問：另一個？"))
        self.plan.update(send={"out": taken()})
        out = self.run_(AT_5)
        self.assertIn("補記到 seq 2", out)
        self.assertIn("已通知到 seq 3", out)

    def test_a_hung_send(self):
        self.plan["send"]["sleep"] = 60
        self.assertIn("不確定有沒有送到", self.run_(code=3, SEND_SECONDS=21))
        self.assertFalse(any(alive(c["pid"]) for c in self.orca_calls()))
        self.assertTrue(self.wakes()[-1]["unsure"])


class ChatCommands(ChatRounds):
    """印給人跑的命令：Chat 識別碼不配 terminal 的命令。"""

    def test_every_printed_command_fits_the_chat(self):
        url = "https://github.com/o/app/issues/5#issuecomment-1"
        self.gh["issues"] = [self.issue(5, comments=[self.comment(5, "提問：？")])]
        self.snap()
        poll = self.cli("events", "poll")
        self.assertIn(f"orca agent show --id {CHAT} --json", poll)
        self.assertIn(f"orca agent send --id {CHAT} --text", poll)
        shown = {name: self.write(f"{name}.json", value) for name, value in
                 (("idle", status()), ("busy", status("working", "working")), ("waiting", status("waiting", "waiting")), ("other", status(handle=OTHER)), ("screen", screen()))}
        notify = ("notify", "--url", url, "--terminal", CHAT)
        self.cli(*notify, code=64)
        self.assertIn("orca agent show", self.err)
        from devflow.dispatch import record_path
        record = record_path(self.logs, 5)
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text("{}", encoding="utf-8")
        send = ("dispatch-send", 5, "--task-file", self.task_file(), "--terminal", CHAT)
        out = poll
        for args in (notify, send):
            for name in ("idle", "busy"):
                out += self.cli(*args, "--screen-file", shown[name])
            for name in ("waiting", "other", "screen"):
                self.cli(*args, "--screen-file", shown[name], code=1)
        self.assertEqual(out.count(f"orca agent send --id {CHAT}"), 5)
        self.assertIn("orca agent wait", out)
        self.assertIn("主對話不在回合中", poll)
        self.cli("notify", "--url", url, "--terminal", "term_b", "--screen-file", shown["idle"], code=1)  # Chat 的狀態不能當成 terminal 的畫面
        self.cli("events", "woke", "--screen-file", shown["waiting"], code=1)
        self.cli("events", "woke", "--screen-file", shown["idle"])
        self.cli("coordinator", "handoff")
        out += self.cli("coordinator", "take-over", "coord-1", "--terminal", "term_b", "--session", "coord-2")
        self.assertIn(f"orca agent read --id {CHAT}", out)
        self.assertIn("請使用者在 Orca 關掉這個 Chat 分頁", out)
        self.assertNotRegex(out, r"orca terminal (read|send)")

    def test_a_terminal_that_is_really_a_chat_says_how_to_register(self):
        for handle in ("structworker_a", "structured-agent-session-a"):
            self.cli("coordinator", "beat", "--terminal", handle)
            self.assertIn("改用 orca_session_id:<id> 登記", self.run_(code=3))
        self.assertEqual(self.orca_calls(), [])


class Manual(Rounds):
    def test_the_schedule_examples(self):
        text = (SKILL / "references" / "platforms.md").read_text(encoding="utf-8").split("## 定時跑一輪\n")[1].split("\n## ")[0]
        plist = plistlib.loads(re.search(r"```xml\n(.*?)```", text, re.S)[1].encode())
        self.assertEqual(plist["ProgramArguments"][-2:], ["events", "run"])
        self.assertEqual(plist["ProcessType"], "Interactive")
        self.assertIn("PATH", plist["EnvironmentVariables"])
        self.assertNotRegex(text, r"/Users/|/home/")
        if shutil.which("systemd-analyze"):
            service, timer = re.findall(r"```ini\n(.*?)```", text, re.S)
            files = [self.write("devflow-x.service", re.sub(r"\{\{PYTHON\}\}", sys.executable, service).replace("{{", "/").replace("}}", "")), self.write("devflow-x.timer", timer)]
            done = subprocess.run(["systemd-analyze", "verify", *files], capture_output=True, text=True)
            self.assertNotIn("devflow-x", done.stderr)
        for words in ("定時連 GitHub", "launchctl bootout", "systemctl --user disable --now", "crontab -e", "launchctl print", "list-timers", "不會自己", "`{{NAME}}` 是", "`%%`", "loginctl enable-linger", "`&amp;`", "心跳過期時照送", "捲出畫面", "`result.send.accepted`"):
            self.assertIn(words, text)
        chat = text.split("### 統籌在 Orca Chat\n")[1].split("\n### ")[0]
        for words in ("**設定**", "**驗證**", "**停用**", "- 限制：", "ORCA_AGENT_SESSION_ID", "下一輪再看", "orca agent wait", "送出逾時沒有 `requestId`", "以失敗結束也算已送出"):
            self.assertIn(words, chat)
