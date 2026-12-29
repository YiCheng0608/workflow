"""換手條件自動偵測：hook 記壓縮、從對話紀錄讀次數與 context、讀不到時怎麼印。"""

import json
import os
import subprocess

from flow import Flow

SESSION = "coord-1"


def call(tokens, side=False, **message):
    """Claude Code 的一次模型呼叫；三種輸入 token 都要算。"""
    return {"type": "assistant", "isSidechain": side,
            "message": {"model": "claude-x", "usage": {"input_tokens": 2, "cache_read_input_tokens": tokens - 5, "cache_creation_input_tokens": 3}, **message}}


def boundary(side=False, **more):
    return {**more, "type": "system", "subtype": "compact_boundary", "isSidechain": side, "compactMetadata": {"trigger": "auto"}}


def codex(tokens):
    return {"type": "event_msg", "payload": {"type": "token_count", "info": {
        "total_token_usage": {"input_tokens": 9_999_999}, "last_token_usage": {"input_tokens": tokens, "cached_input_tokens": tokens}}}}


class Compaction(Flow):
    def setUp(self):
        super().setUp()
        self.snap()
        self.times = 0

    def compaction(self, agent="", event="PostCompact", session=SESSION, **more):
        """一次壓縮的 hook 輸入，每次的摘要都不同。欄位照 Claude Code 2.1.358 實測：子代理的 session_id 與 transcript_path 都是父 session 的，只多 agent_id、agent_type。"""
        self.times += 1
        return {"session_id": session, "transcript_path": f"/x/{session}.jsonl", "cwd": str(self.root), "prompt_id": "p",
               "hook_event_name": event, "trigger": "auto", "compact_summary": f"機密摘要 {self.times}",
               **({"agent_id": agent, "agent_type": "general-purpose"} if agent else {}), **more}

    def hook(self, *args, **more):
        return self.cli("hook", stdin=json.dumps(self.compaction(*args, **more)))

    def record(self, *rows, where=".claude/projects/-x", name=f"{SESSION}.jsonl", end="\n"):
        text = "\n".join(r if isinstance(r, str) else json.dumps(r, ensure_ascii=False) for r in rows) + end
        return self.write(self.home.relative_to(self.box) / where / name, text)

    def both(self, *want, code=0, args=(), absent=()):
        """patrol 與 coordinator beat 的判定相同。"""
        for command in (("patrol",), ("coordinator", "beat")):
            with self.subTest(command):
                out = self.cli(*command, *args, code=code)
                for text in want:
                    self.assertIn(text, out)
                for text in absent:
                    self.assertNotIn(text, out)

    # --- hook

    def test_only_the_main_conversation_counts(self):
        """同一個 session_id：主對話 1 次、子代理 2 次，讀到 1。"""
        self.hook(agent="a1")
        self.hook()
        self.hook(agent="a2")
        self.both("壓縮 1 次", absent=["換手條件"])
        self.hook()
        self.both("壓縮 2 次（上限 2）", code=10)

    def test_subagents_alone_never_reach_the_limit(self):
        for n in range(3):
            self.hook(agent=f"a{n}")
        self.both("壓縮 0 次", absent=["換手條件"])

    def test_the_hook_keeps_no_content_and_other_sessions_apart(self):
        self.hook()
        self.hook(session="eng-1")
        self.hook(session="eng-1")
        self.hook(session="../x")
        folder = self.logs / "compactions"
        self.assertEqual(sorted(f.name for f in folder.iterdir()), ["coord-1.jsonl", "eng-1.jsonl"])
        self.assertEqual(set(json.loads((folder / "coord-1.jsonl").read_text(encoding="utf-8"))), {"at", "trigger", "agent_id", "summary"})
        self.assertNotIn("機密", (folder / "coord-1.jsonl").read_text(encoding="utf-8"))
        self.both("壓縮 1 次")

    def test_project_and_personal_hooks_count_one_compaction_once(self):
        """兩處都接了 hook：Claude Code 對同一次壓縮用同一份輸入各跑一次。"""
        commands = []
        for scope in ("project", "user"):
            self.cli("install", "--target", f"claude-{scope}")
            entry, = json.loads(self.cli("hook-config", "--provider", "claude", "--scope", scope))["hooks"]["PostCompact"]
            commands.append(entry["hooks"][0]["command"])
        self.assertNotEqual(*commands)
        env = {**self.env, "CLAUDE_PROJECT_DIR": str(self.root)}
        for agent, want, code in (("", "壓縮 1 次", 0), ("a1", "壓縮 1 次", 0), ("", "壓縮 2 次（上限 2）", 10)):
            doc = json.dumps(self.compaction(agent))
            for command in commands:
                done = subprocess.run(["sh", "-c", command], cwd=self.root, env=env, input=doc, capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(done.returncode, 0, done.stderr)
            self.both(want, code=code)
        self.assertEqual(len((self.logs / "compactions" / f"{SESSION}.jsonl").read_text(encoding="utf-8").splitlines()), 6)

    def test_without_a_summary_nothing_is_counted_twice(self):
        for missing in (None, "", 5):
            self.hook(compact_summary=missing)
        self.both("壓縮 1 次", absent=["換手條件"])
        self.hook()
        self.both("壓縮 1 次", absent=["換手條件"])
        self.hook()
        self.both("壓縮 2 次", code=10)

    def test_only_a_finished_compaction_counts(self):
        self.hook(event="PreCompact")
        self.assertFalse((self.logs / "compactions").exists())

    # --- 對話紀錄

    def test_the_claude_transcript_gives_both_numbers(self):
        self.record(call(900_000), boundary(), call(50_000, side=True), boundary(side=True), call(320_000), call(999_999, side=True),
                    call(999_999, model="<synthetic>"), {"type": "user", "message": {"content": "\"compact_boundary\" \"compacted\""}})
        self.record(boundary(side=True), call(999_999, side=True), where=f".claude/projects/-x/{SESSION}/subagents", name="agent-a1.jsonl")
        self.both("壓縮 1 次", "context 320000", absent=["換手條件", "讀不到"])
        self.record(call(320_001))
        self.both("壓縮 0 次", "context 320001（門檻 320000）", code=10)
        self.record(call(9), boundary(), boundary(), call(9))
        self.both("壓縮 2 次（上限 2）", code=10)

    def test_a_boundary_written_again_is_the_same_one(self):
        self.record(boundary(uuid="u1"), call(7), boundary(uuid="u1"))
        self.both("壓縮 1 次", "context 7", absent=["換手條件"])
        self.record(boundary(uuid="u1"), boundary(uuid="u2"), call(7))
        self.both("壓縮 2 次", code=10)

    def test_the_codex_rollout_gives_both_numbers(self):
        where = ".codex/sessions/2026/12/28"
        self.record({"type": "session_meta", "payload": {}}, codex(330_000), {"type": "compacted", "payload": {}}, codex(0), codex(15_000),
                    {"type": "event_msg", "payload": {"type": "token_count", "info": None}},
                    where=where, name=f"rollout-2026-12-28T10-00-00-{SESSION}.jsonl")
        self.record({"type": "compacted", "payload": {}}, codex(900_000), where=where, name="rollout-2026-12-28T10-01-00-sub-1.jsonl")
        self.both("壓縮 1 次", "context 15000", absent=["換手條件", "讀不到"])

    def test_the_agents_own_folder_is_followed_and_the_newest_wins(self):
        os.utime(self.record(call(1111)), (1, 1))
        self.write("設定/projects/-x/coord-1.jsonl", json.dumps(call(2222)) + "\n")
        self.env["CLAUDE_CONFIG_DIR"] = str(self.box / "設定")
        self.both("context 2222")

    def test_the_larger_count_is_used(self):
        """hook 中途才裝，或紀錄換了寫法：同一次只算一次之後，兩邊都只會少算。"""
        self.hook()
        self.record(boundary(), boundary(), call(9))
        self.both("壓縮 2 次", code=10)
        self.record(call(9))
        self.both("壓縮 1 次", "context 9")

    # --- 手動給的優先

    def test_given_numbers_win_one_by_one(self):
        self.record(boundary(), boundary(), call(400_000))
        self.both("已達換手條件", code=10)
        self.both(args=("--compactions", 0, "--context", 0), absent=["換手條件", "context 400000"])
        self.both("context 400000", code=10, args=("--compactions", 0), absent=["壓縮"])
        self.both("壓縮 2 次", code=10, args=("--context", 0), absent=["400000"])

    # --- 讀不到

    def test_nothing_to_read_is_not_zero(self):
        self.both("壓縮次數讀不到：找不到這個 session 的對話紀錄；hook 也沒有", "context 讀不到：找不到", absent=["壓縮 0 次", "換手條件"])

    def test_an_unknown_format_is_not_zero(self):
        usage = "對話紀錄的格式不認得"
        for rows in (["不是 JSON"], ["[]"], [""], [{"type": "turn", "tokens": 5}], [{"type": "assistant", "message": "x"}],
                     [{"type": "assistant", "message": {"usage": {"input_tokens": "5"}}}], [{"type": "event_msg", "payload": None, "x": "token_count"}],
                     ["[" * 100_000 + '"assistant"']):
            with self.subTest(str(rows)[:60]):
                self.record(*rows)
                self.both(f"壓縮次數讀不到：{usage}", f"context 讀不到：{usage}", absent=["壓縮 0 次", "換手條件"])
        self.hook()
        self.both(f"壓縮 1 次（另一個來源讀不到：{usage}", f"context 讀不到：{usage}")

    def test_a_broken_row(self):
        self.record(call(5000), '{"type":"system","subtype":"compact_boundary",', call(6000))
        self.both("壓縮次數讀不到：對話紀錄裡有壓縮的那一列讀不懂", absent=["壓縮 0 次"])
        self.record(call(5000), '{"type":"system","subtype":"compact_boundary",', end="")  # 正在寫的最後一列
        self.both("壓縮 0 次", "context 5000")
        self.record(call(5000), boundary())
        self.both("壓縮 1 次", "context 讀不到：最後一次壓縮之後")

    def test_a_broken_hook_log(self):
        log = self.logs / "compactions" / f"{SESSION}.jsonl"
        log.parent.mkdir()
        for text in ("{半列\n", '{"at": "x"}\n', '{"agent_id": "", "summary": 5}\n'):
            with self.subTest(text):
                log.write_text(text, encoding="utf-8")
                self.both("壓縮次數讀不到：", "hook 的壓縮紀錄有讀不懂的列", absent=["壓縮 0 次"])
        self.record(boundary(), call(7))
        self.both("壓縮 1 次（另一個來源讀不到：hook 的", "context 7")

    def test_no_permission(self):
        if os.name == "nt" or not os.geteuid():
            self.skipTest("這個帳號不受檔案權限限制")
        file = self.record(call(7))
        file.chmod(0)
        self.both("壓縮次數讀不到：讀檔失敗", "context 讀不到：讀檔失敗")
