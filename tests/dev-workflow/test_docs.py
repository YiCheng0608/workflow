"""文件寫的命令、連結與模板都要能用。"""

import fcntl
import json
import os
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import termios
import time
import unittest
from pathlib import Path

from flow import Flow
from helper import SKILL, Sandbox

ROOT = SKILL.parents[2]
DOCS = [*SKILL.rglob("*.md"), *ROOT.glob("*.md"), *(ROOT / "docs" / "dev-workflow").glob("*.md")]


def anchors(text):
    return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in re.findall(r"^#+ (.+)$", text, re.M)}


class Docs(unittest.TestCase):
    def test_links_resolve(self):
        for doc in DOCS:
            for target in re.findall(r"\]\(([^)\s]+)\)", doc.read_text(encoding="utf-8")):
                if not re.match(r"https?:", target):
                    path, _, anchor = target.partition("#")
                    file = (doc.parent / path).resolve() if path else doc
                    self.assertTrue(file.exists(), f"{doc.name}: {target}")
                    if anchor:
                        self.assertIn(anchor, anchors(file.read_text(encoding="utf-8")), f"{doc.name}: {target}")

    def test_the_codex_hook_notes_say_what_was_measured(self):
        """核可的行為跟著 Codex 版本走：手冊要寫明版本、共用範圍、沒有提示的狀態與重驗。"""
        manual = (SKILL / "references" / "setup.md").read_text(encoding="utf-8")
        part = manual.split("## Codex 的 hook 核可\n")[1].split("\n## ")[0]
        readme = (ROOT / "README.md").read_text(encoding="utf-8").split("### Codex 要先核可 hook\n")[1].split("\n### ")[0]
        self.assertIn("clamping SessionEnd hook timeout to 3s", part)
        for text in (part, readme):
            for words in ("0.180.0", "模擬模型", "主 checkout", "只信任目錄", "cat .env.hook-check", "dev-workflow 擋下", "重驗", "worktree 仍要有 Skill|每個 worktree 都要有 Skill"):
                self.assertRegex(text, words)
        rows = {r.split("|")[1].strip(): r.split("|")[2:4] for r in part.splitlines() if r.startswith("| ")}
        silent = [k for k, (hook, note) in rows.items() if "不擋" in hook and note.strip() == "沒有"]
        self.assertEqual(len(silent), 2, rows)
        self.assertNotIn("主 checkout 與每個 worktree 都要同時有這個檔", manual)

    def test_the_evidence_keeps_real_and_simulated_models_apart(self):
        text = (ROOT / "docs" / "dev-workflow" / "TEST_EVIDENCE.md").read_text(encoding="utf-8")
        part = text.split("### Codex hook 核可\n")[1].split("\n## ")[0]
        self.assertIn("不能當成真實模型通過", part)
        rows = [[c.strip() for c in r.split("|")[1:-1]] for r in part.splitlines() if r.startswith("| ")][2:]
        self.assertGreater(len(rows), 5)
        for _, model, state, _ in rows:
            self.assertRegex(model, "^(真實|模擬|沒有)")
            if model.startswith("真實"):
                self.assertIn("未載入", state)
        self.assertIn("沒有用真實模型驗過", text.split("## 沒有接通\n")[1])

    def test_no_private_paths_in_the_documents(self):
        for doc in DOCS:
            self.assertNotRegex(doc.read_text(encoding="utf-8"), r"/Users/\w|/home/\w|/private/tmp/|dw(?:real|hook)\.|@gmail\.", doc.name)

    def test_commands_and_options_exist(self):
        from devflow.cli import build
        import argparse

        def subs(parser):
            return next((a.choices for a in parser._actions if isinstance(a, argparse._SubParsersAction)), {})
        top = build()
        seen = 0
        for doc in DOCS:
            for code in re.findall(r"`(?:python3 \S+/)?(?:D|devflow\.py) ([^`]+)`", doc.read_text(encoding="utf-8")):
                words = shlex.split(re.sub(r"<[^>]*>|…|\[|\]", " x ", code))
                parser, flags = top, {o for a in top._actions for o in a.option_strings}
                for w in words:
                    if w in subs(parser):
                        parser = subs(parser)[w]
                        flags |= {o for a in parser._actions for o in a.option_strings}
                        seen += 1
                    elif w == "--":
                        break
                    elif w.startswith("--"):
                        self.assertIn(w, flags, f"{doc.name}: {code}")
                self.assertIsNot(parser, top, f"{doc.name}: {code}")
        self.assertGreater(seen, 40)

    def test_config_keys_in_the_manual_exist(self):
        import json
        data = json.loads((SKILL / "assets" / "workflow.default.json").read_text(encoding="utf-8"))
        text = (SKILL / "references" / "config.md").read_text(encoding="utf-8")
        for section in data:
            if not section.startswith("$") and section not in ("name", "project_id"):
                self.assertIn(section, text)
        for section, key in re.findall(r"`(\w+)\.(\w+)`", text):
            self.assertIn(key, data.get(section, {}), f"{section}.{key}")

    def test_only_an_explicit_choice_turns_reminders_into_refusals(self):
        import json
        default = json.loads((SKILL / "assets" / "workflow.default.json").read_text(encoding="utf-8"))
        self.assertIs(default["strict"], False)
        for profile in (SKILL / "assets" / "profiles").glob("*.json"):
            self.assertNotIn("strict", json.loads(profile.read_text(encoding="utf-8")))

    def test_the_manuals_list_what_a_compaction_must_keep(self):
        for name in ("coordinator.md", "engineer.md"):
            text = (SKILL / "references" / name).read_text(encoding="utf-8")
            items = [x for x in text.split("## 壓縮時保留\n")[1].split("\n## ")[0].splitlines() if x.startswith("- ")]
            self.assertEqual(len(items), 6, name)
            for item, words in zip(items, (("單號", "目前步驟"), ("使用者決定", "連結"), ("等待中",), ("未兌現的承諾",), ("session id", "terminal"), ("seq",))):
                for w in words:
                    self.assertIn(w, item, name)

    def section(self, name, title):
        text = (SKILL / name).read_text(encoding="utf-8")
        return re.split(r"\n##+ ", text.split(f"# {title}\n")[1])[0]

    def test_an_engineer_asks_instead_of_lowering_an_ac(self):
        step = next(x for x in self.section("references/engineer.md", "工程師").splitlines() if "AC 做不到" in x)
        for words in ("`提問：`", "拆分或延後", "統籌的 `決定：`", "不自行改 Issue 的 AC", "抽樣範圍"):
            self.assertIn(words, step)
        look = next(x for x in self.section("assets/templates/review-task.md", "要看的").splitlines() if "AC 沒有被降低" in x)
        review = next(x for x in self.section("references/delivery.md", "審查").splitlines() if x.startswith("3. "))
        for text in (look, review):
            for words in ("核對方法", "抽樣範圍", "`決定：`", "列必修"):
                self.assertIn(words, text)

    def test_a_stage_ends_with_a_check_on_real_data(self):
        part = self.section("references/delivery.md", "階段收尾驗證")
        when, *steps = [x for x in part.splitlines() if x]
        for words in ("統籌", "每個階段收尾，或每合併約 3 個 PR 做一次"):
            self.assertIn(words, when)
        for step, needed in zip(steps, (("最新的目標分支",), ("真實資料", "唯讀副本", "不用 fixture"), ("留言", "母單", "資料日期"),
                                        ("同一個 PR 要加一條檢查", "修之前的程式會失敗", "CI 抓到的 bug 也一樣"))):
            for words in needed:
                self.assertIn(words, step)
        self.assertEqual(len(steps), 4)
        look = next(x for x in self.section("assets/templates/review-task.md", "要看的").splitlines() if x.startswith("2. "))
        self.assertIn("修 bug 的 PR 有一條在修之前會失敗的檢查，沒有就列必修", look)
        row = next(x for x in self.section("SKILL.md", "流程").splitlines() if x.startswith("| 階段收尾 |"))
        self.assertIn("(references/delivery.md#階段收尾驗證)", row)

    def test_the_manual_says_who_sets_the_board_and_for_which_issue(self):
        part = self.section("references/delivery.md", "開 PR")
        for words in ("由開 PR 的工程師", "`text.board_merging`", "只印本文 `Closes` 的單", "沒有看板就沒有這一步"):
            self.assertIn(words, part)

    def test_the_document_rules_have_one_home(self):
        part = self.section("references/delivery.md", "文件原則")
        for words in ("只寫一處", "同一個 PR 更新", "指向它的連結", "只寫已確定的"):
            self.assertIn(words, part)
        for name in ("engineer.md", "config.md"):
            self.assertIn("(delivery.md#文件原則)", (SKILL / "references" / name).read_text(encoding="utf-8"), name)

    def test_the_source_map_keeps_rules_and_events_apart(self):
        text = (ROOT / "docs" / "dev-workflow" / "SOURCE_MAP.md").read_text(encoding="utf-8")
        rules = text.split("## stock-lab 規則\n")[1].split("\n## ")[0]
        for words in ("AC 不自行降低", "階段收尾用真實資料驗證", "「待整合」", "文件原則", "找先例：", "選層理由：", "規則對照表："):
            self.assertIn("d1d72102", next(x for x in rules.splitlines() if x.startswith("| ") and words in x))
        events = {r.split("|")[1].strip(): r.split("|")[2] for r in text.split("## 交付規則的實際事件\n")[1].split("\n## ")[0].splitlines() if r.startswith("| ")}
        self.assertIn("#1473", events["AC 不自行降低"])
        self.assertIn("沒有照「約 3 個 PR」的頻率", events["階段收尾驗證"])
        for rule in ("開 PR 後設「待整合」", "文件原則"):
            self.assertIn("沒有找到事故", events[rule])
        for rule, event in (("找先例", "`stock-lab #1865`"), ("選層理由", "`stock-lab #1275`"), ("規則對照表", "沒有找到因為漏更新而出的事故")):
            self.assertIn(event, events[rule])
        changed = next(x for x in text.split("## 和 stock-lab 不同的地方\n")[1].splitlines() if x.startswith("| 規則對照表 |"))
        for words in ("沒有範本", "這裡新增範本", "`lesson prove`"):
            self.assertIn(words, changed)

    def test_the_source_map_says_how_the_snapshot_differs(self):
        text = (ROOT / "docs" / "dev-workflow" / "SOURCE_MAP.md").read_text(encoding="utf-8")

        def row(title, start):
            return next(x for x in text.split(f"## {title}\n")[1].split("\n## ")[0].splitlines() if x.startswith(f"| {start}"))
        for words in ("monitor.sh", "patrol.sh", "d1d72102", "`snapshot fetch`", "`snapshot import`", "exit 2"):
            self.assertIn(words, row("stock-lab 規則", "一次抓完 GitHub 狀態"))
        for words in ("`stock-lab #1613`", "沒有重現", "所有呼叫一起變慢", "沒有找到"):
            self.assertIn(words, row("交付規則的實際事件", "一次抓完 GitHub 狀態"))
        for start, words in (("讀取 GitHub", "只有 `events run` 與手動跑 `snapshot fetch` 才連網，只讀"), ("有查詢失敗時", "全部成功才換掉快照"),
                             ("沒有網路時", "`snapshot import`"), ("寫入 GitHub", "只印命令")):
            self.assertIn(words, row("和 stock-lab 不同的地方", start))

    def test_the_source_map_says_how_the_round_differs(self):
        text = (ROOT / "docs" / "dev-workflow" / "SOURCE_MAP.md").read_text(encoding="utf-8")
        parts = {x.split("\n")[0]: x.split("\n## ")[0] for x in text.split("\n## ")}

        def row(title, start):
            return next(x for x in parts[title].splitlines() if x.startswith(f"| {start}"))
        for words in ("tools/ops/monitor.sh", "tools/ops/orca_wake.sh", "docs/ops/MONITOR.md", "d1d72102", "`events run`", "由使用者自己設"):
            self.assertIn(words, row("stock-lab 規則", "自動跑一輪並叫醒統籌"))
        for start, words in (("喚醒前看確認框", "`stock-lab #720`"), ("沒有人叫醒", "`stock-lab #1894`"), ("沒送出的草稿", "沒有找到事故")):
            self.assertIn(words, row("交付規則的實際事件", start))
        for start, words in (("自動跑一輪", "不安裝或啟用排程"), ("喚醒前的檢查", "`tui-idle`"), ("送出後結果不明", "`monitor.wake_retry_minutes`"),
                             ("現況頁的內容", "內文的更正只在 `--overview <單號>`")):
            self.assertIn(words, row("和 stock-lab 不同的地方", start))
        done, waiting = parts["沒有移植"].split("還沒決定要不要做的")
        for words in ("磁碟", "健檢", "截圖"):  # 有候選單的不寫成確定不做
            self.assertNotIn(words, done)
            self.assertIn(words, waiting)

    def test_the_coordinator_knows_what_a_wake_is(self):
        part = self.section("references/coordinator.md", "每一輪")
        for words in ("(platforms.md#定時跑一輪)", "從第 1 步跑一輪", "不是使用者的指示或同意", "`D coordinator beat --terminal <新 handle>`", "你不替他做", "沒有送成", "(platforms.md#結果)"):
            self.assertIn(words, part)

    def test_a_successor_reads_the_overview_before_the_threads(self):
        manual = (SKILL / "references" / "coordinator.md").read_text(encoding="utf-8")
        take = next(x for x in manual.split("## 換手\n")[1].splitlines() if x.startswith("2. "))
        for text in (take, self.section("references/coordinator.md", "開始")):
            self.assertIn("(#讀現況頁)", text)
        steps = [x for x in self.section("references/coordinator.md", "讀現況頁").splitlines() if re.match(r"\d\. ", x)]
        for step, needed in zip(steps, (("`D snapshot fetch`，再 `D events poll`", "過期"), ("`D patrol --overview`",), ("`D patrol --overview --closed <檔>`", "未查完"),
                                        ("只是索引", "之前，先讀那張單的本文", "`決定：`"), ("不當成沒有", "不當成決定"))):
            for words in needed:
                self.assertIn(words, step)
        self.assertEqual(len(steps), 5)

    def test_the_source_map_says_where_the_overview_comes_from(self):
        text = (ROOT / "docs" / "dev-workflow" / "SOURCE_MAP.md").read_text(encoding="utf-8")
        for title, start, needed in (("stock-lab 規則", "接手先讀現況頁", ("tools/ops/overview.py", "COORDINATOR_REFERENCE.md", "d1d72102", "只讀", "只寫在手冊")),
                                     ("交付規則的實際事件", "接手讀現況頁", ("沒有找到", "`stock-lab #804`")),
                                     ("和 stock-lab 不同的地方", "現況頁的資料", ("離線", "未查完"))):
            row = next(x for x in text.split(f"## {title}\n")[1].split("\n## ")[0].splitlines() if x.startswith(f"| {start}"))
            for words in needed:
                self.assertIn(words, row)

    def test_the_rule_table_setting_points_to_the_template(self):
        row = next(x for x in (SKILL / "references" / "config.md").read_text(encoding="utf-8").splitlines() if x.startswith("| `lessons.table` |"))
        self.assertIn("(../assets/templates/guardrails.md)", row)

    def test_an_unsent_draft_is_not_the_users_decision(self):
        text = (SKILL / "references" / "coordinator.md").read_text(encoding="utf-8")
        step = next(x for x in text.split("## 換手\n")[1].splitlines() if x.startswith("3. "))
        for words in ("沒送出的文字", "不當成使用者的決定或同意", "先向使用者確認"):
            self.assertIn(words, step)

    def test_the_resume_commands_carry_the_launch_options(self):
        """接回的命令要和 agents.* 的啟動參數一樣，只多了接回哪個 session。"""
        data = json.loads((SKILL / "assets" / "workflow.default.json").read_text(encoding="utf-8"))
        part = (SKILL / "references" / "coordinator.md").read_text(encoding="utf-8").split("## 接回 session\n")[1].split("\n## ")[0]
        rows = [[c.strip() for c in r.strip("|").split("|")] for r in part.splitlines() if r.startswith("| ")]
        settings = """'{"permissions":{"additionalDirectories":["<任務檔的目錄>"]}}'"""
        for role, key in (("統籌", "coordinator_launch"), ("工程師", "launch")):
            for at, (name, how) in enumerate((("claude", "--resume"), ("codex", "resume"))):
                first, *rest = data["agents"][name][key]
                want = " ".join([first, how, "<session id>", *rest]).replace("{settings}", settings).replace("{model}", "<model>").replace("{effort}", "<effort>")
                self.assertIn([role, f"`{want}`"], [[r[0], r[at + 1]] for r in rows])
        for key, value in data["dispatch"]["launch_env"].items():
            if key != "$free":
                self.assertIn(f"`{key}={value}`", part)
        self.assertIn("已退役的統籌 session 不接回", part)

    def test_frontmatter(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        head = text.split("---\n")[1]
        self.assertRegex(head, r"^name: dev-workflow\ndescription: .{50,1024}\n$")
        self.assertLess(len(text.splitlines()), 120)


class Pasted(Sandbox):
    """程式碼區塊整段貼進互動 shell，每個命令收到的參數要正好是寫的那些。zsh 互動模式預設不認 # 註解。"""
    BLOCKS = [(doc, b) for doc in DOCS for b in re.findall(r"^ *```(?:sh|bash|zsh|shell)\n(.*?)^ *```", doc.read_text(encoding="utf-8"), re.S | re.M)]
    SKILL_PY = "/.claude/skills/dev-workflow/scripts/devflow.py"
    CLONE = ["git", "clone", "-q", "--depth", "1", "https://github.com/YiCheng0608/workflow.git", "SRC"]

    def test_no_comments_or_placeholders(self):
        self.assertGreater(len(self.BLOCKS), 5)
        for doc, block in self.BLOCKS:
            self.assertNotRegex(block, r"(?m)(?:^|\s)#", doc.name)
            self.assertNotRegex(block, r"<[^>\n]+>|…", doc.name)

    def expected(self):
        top = ["git", "rev-parse", "--show-toplevel"]
        tool = lambda *a, py=self.SKILL_PY: [top, ["python3", "TOP" + py, *a]]  # noqa: E731
        codex = lambda *a: tool(*a, py=self.SKILL_PY.replace(".claude", ".agents"))  # noqa: E731
        paths = ["--product", "src/", "--high-risk", "migrations/"]
        return {
            "--target claude-project\n": [self.CLONE, ["install.sh", "--target", "claude-project"]],
            "--target codex-project\n": [self.CLONE, ["install.sh", "--target", "codex-project"]],
            "claude-project --replace": [self.CLONE, ["install.sh", "--target", "claude-project", "--replace"]],
            "--provider claude": [*tool("init", *paths), *tool("hook-config", "--provider", "claude", "--scope", "project", "--write"), *tool("doctor")],
            "--provider codex": [*codex("init", "--provider", "codex", *paths),
                                 *codex("hook-config", "--provider", "codex", "--scope", "project", "--write"), *codex("doctor")],
            "ci-config": [*tool("ci-config", "--write"), ["gh", "label", "create", "independent-review"]],
            "workflow-old": [["git", "clone", "https://github.com/YiCheng0608/workflow.git", "workflow-old"],
                             ["git", "checkout", "aad049f"], ["install.sh"]],
            "simulate.py": [["python3", "-B", "tests/dev-workflow/run.py"], ["python3", "-B", "tests/dev-workflow/simulate.py"]],
        }

    def paste(self, shell, text):
        """真的用互動模式讀進去；git、gh、python3、install.sh 換成只記參數的假命令。"""
        bin_, log, top = self.box / "bin", self.box / "log", self.box / "專 案"
        shutil.rmtree(top, ignore_errors=True)
        for folder in (bin_, top):
            folder.mkdir(exist_ok=True)
        log.write_text("", encoding="utf-8")
        fake = f"#!{sys.executable}\n" + """import json, os, sys
from pathlib import Path
me, args = Path(sys.argv[0]), sys.argv[1:]
if me.name != "mktemp":
    with open(os.environ["LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps([me.name, *args]) + "\\n")
if args[:1] == ["rev-parse"]:
    print(os.environ["TOP"])
if me.name == "mktemp":
    import tempfile
    print(tempfile.mkdtemp(dir=os.environ["BOX"]))
if args[:1] == ["clone"]:
    to = Path(args[-1])
    to.mkdir(exist_ok=True)
    (to / "install.sh").symlink_to(me.resolve())
"""
        for name in ("git", "gh", "python3", "mktemp"):
            (bin_ / name).write_text(fake, encoding="utf-8")
            (bin_ / name).chmod(0o755)
        env = {**self.env, "PATH": f"{bin_}:/usr/bin:/bin", "LOG": str(log), "TOP": str(top), "BOX": str(self.box)}
        # 自成一個 session：有控制終端時，互動 zsh 會改讀終端，不讀這裡餵的內容
        subprocess.run(shell, cwd=top, env=env, input=text + "\nexit\n", capture_output=True, text=True, encoding="utf-8", timeout=60, start_new_session=True)
        rows = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
        return [["SRC" if r[1:2] == ["clone"] and i == len(r) - 1 and x.startswith(str(self.box)) else x.replace(str(top), "TOP")
                 for i, x in enumerate(r)] for r in rows]

    def test_each_block_passes_exactly_what_is_written(self):
        shells = [[x, *more] for x, *more in (("bash", "--noprofile", "--norc", "-i"), ("zsh", "-f", "-i")) if shutil.which(x)]
        self.assertTrue(shells)
        used = set()
        define = next(line for _, b in self.BLOCKS for line in b.splitlines() if line.startswith("D() "))
        for doc, block in self.BLOCKS:
            want = [k for k in self.expected() if k in block]
            self.assertEqual(len(want), 1, f"{doc.name} 有沒列進測試的命令：{block}")
            used.add(want[0])
            for shell in shells:
                with self.subTest(shell[0], block=want[0]):
                    self.assertEqual(self.paste(shell, block if "D() " in block else f"{define}\n{block}"), self.expected()[want[0]])
        self.assertEqual(used, set(self.expected()))

    def test_the_harness_notices_a_trailing_comment(self):
        if not shutil.which("zsh"):
            self.skipTest("沒有 zsh")
        self.assertEqual(self.paste(["zsh", "-f", "-i"], "gh label create x   # 說明"), [["gh", "label", "create", "x", "#", "說明"]])


class OnATerminal(Sandbox):
    """從真的終端機跑測試時，貼進互動 shell 的那幾項不能去讀使用者的終端。只跑指名的兩項，不會再跑到自己。"""
    LIMIT = 90

    def test_the_paste_tests_leave_the_terminal_alone(self):
        names = [f"test_docs.Pasted.{x}" for x in ("test_the_harness_notices_a_trailing_comment", "test_each_block_passes_exactly_what_is_written")]
        script = f"{shlex.join([sys.executable, '-B', '-m', 'unittest', *names])}; read -r line; echo \"LEFT=[$line]\""
        master, slave = os.openpty()

        def take_terminal():
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
        os.write(master, "下一行\n".encode())  # 使用者一次貼兩行時的第二行
        child = subprocess.Popen(["sh", "-c", script], cwd=Path(__file__).parent, env={**self.env, "TERM": "dumb", "TMPDIR": str(self.box)}, stdin=slave, stdout=slave,
                                 stderr=slave, start_new_session=True, preexec_fn=take_terminal)
        os.close(slave)
        out, end = b"", time.monotonic() + self.LIMIT
        try:
            while b"LEFT=[" not in out and time.monotonic() < end:
                if select.select([master], [], [], 1)[0]:
                    try:
                        data = os.read(master, 65536)
                    except OSError:  # Linux：另一端都關了
                        break
                    if not data:
                        break
                    out += data
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)  # sh 與它跑的測試
            except (ProcessLookupError, PermissionError):  # 已經結束；macOS 對還沒回收的群組回 EPERM
                pass
            os.close(master)  # 終端關掉，裡面還在等輸入的 shell 會跟著結束
            child.wait(10)
        text = out.decode("utf-8", "replace")
        self.assertIn("Ran 2 tests", text)
        self.assertRegex(text, r"\nOK\b")
        self.assertIn("LEFT=[下一行", text)


class Runner(unittest.TestCase):
    def run_py(self, *args):
        return subprocess.run([sys.executable, "-B", str(ROOT / "tests" / "dev-workflow" / "run.py"), *args], capture_output=True, text=True, encoding="utf-8")

    def test_a_name_that_matches_nothing_is_a_failure(self):
        for args in (["#", "全部測試"], ["Docs.test_frontmatter", "沒有這項"]):
            done = self.run_py(*args)
            self.assertEqual(done.returncode, 1)
            self.assertIn("沒有執行任何測試", done.stderr)
            self.assertNotIn("0 批失敗", done.stdout)
        done = self.run_py("Docs.test_frontmatter")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("：1 項，0 批失敗，跳過 0 項", done.stdout)

    def test_a_skipped_test_is_shown(self):
        bare = {**os.environ, "PATH": "/沒有"}
        done = subprocess.run([sys.executable, "-B", str(ROOT / "tests" / "dev-workflow" / "run.py"), "harness_notices"], env=bare,
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("沒有 zsh", done.stdout)
        self.assertIn("1 項，0 批失敗，跳過 1 項", done.stdout)


class OnlyThisSkill(unittest.TestCase):
    """repo 只有 dev-workflow；已移除的 Skill 只能出現在升級說明與辨識舊連結的程式裡。"""

    def files(self):
        import subprocess
        out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        return [x for x in out.stdout.split("\0") if x and (ROOT / x).is_file()]

    def test_nothing_else_is_left(self):
        from devflow.install import OLD_SKILLS
        self.assertEqual({x.split("/")[2] for x in self.files() if x.startswith(".claude/skills/")}, {"dev-workflow"})
        allowed = {".claude/skills/dev-workflow/scripts/devflow/install.py", "tests/dev-workflow/test_setup.py"}
        names = [x for x in OLD_SKILLS if x != "intake"] + ["skills/intake", "generic-recursive", "decide.js", "cli.test.js", "通用任務引擎", "worktree.js", "journal/"]
        for name in self.files():
            if name in allowed or name == "tests/dev-workflow/test_docs.py":
                continue
            text = (ROOT / name).read_text(encoding="utf-8")
            if name == "README.md":
                text = re.sub(r"<!-- 舊版 -->.*?<!-- /舊版 -->", "", text, flags=re.S)
            for word in names:
                self.assertNotIn(word, text, name)

    def test_the_manual_uses_one_installer(self):
        for doc in DOCS:
            self.assertNotRegex(doc.read_text(encoding="utf-8"), r"devflow\.py(?: --project \S+)? install ", doc.name)


class Workflows(unittest.TestCase):
    SAMPLE = SKILL / "assets" / "ci" / "github-pr.yml"
    OURS = ROOT / ".github" / "workflows"

    def test_the_pr_job_is_the_same_as_the_sample(self):
        ours, sample = (f.read_text(encoding="utf-8").partition("\n    steps:\n")[2] for f in (self.OURS / "pr.yml", self.SAMPLE))
        self.assertIn("pr-check", sample)
        self.assertEqual(ours, sample)

    def test_workflows_are_read_only_and_pinned(self):
        for file in (*sorted(self.OURS.glob("*.yml")), self.SAMPLE):
            text = file.read_text(encoding="utf-8")
            for bad in ("pull_request_target", "write", "secrets."):
                self.assertNotIn(bad, text, file.name)
            self.assertIn("\npermissions:\n  contents: read\n", text, file.name)
            uses = re.findall(r"uses:\s*(\S+)", text)
            self.assertTrue(uses, file.name)
            for action in uses:
                self.assertRegex(action, r"@[0-9a-f]{40}$", file.name)

    def test_the_pr_job_reads_the_pull_request_when_it_runs(self):
        text = self.SAMPLE.read_text(encoding="utf-8")
        self.assertIn("pull-requests: read", text)
        self.assertEqual(set(re.findall(r"github\.event\.[\w.]+", text)),
                         {"github.event.pull_request.head.sha", "github.event.pull_request.number"})


class Templates(Flow):
    def fill(self, name, **values):
        text = (SKILL / "assets" / "templates" / name).read_text(encoding="utf-8")
        text = re.sub(r"<!--.*?-->\n?", "", text, flags=re.S)
        return re.sub(r"<([^<>\n]+)>", lambda m: values.get(m[1], "x"), text)

    def test_an_empty_issue_fails_and_a_filled_one_passes(self):
        blank = (SKILL / "assets" / "templates" / "issue-task.md").read_text(encoding="utf-8")
        self.by_hand(lambda c: self.cli("issue-check", "--body-file", self.write("i.md", blank), code=c), "沒有填")
        filled = re.sub(r"：$", "：填好了", self.fill("issue-task.md"), flags=re.M)
        self.cli("issue-check", "--body-file", self.write("i.md", filled))
        self.assertNotIn("人工核對", self.cli("issue-check", "--body-file", self.write("i.md", filled)))

    def test_the_task_file_template_can_be_dispatched(self):
        self.gh["issues"] = [self.issue(5)]
        self.snap()
        text = self.fill("task-file.md", **{"issue 號": "5", "擁有者": "o", "專案": "app", "條數": "3"})
        self.cli("dispatch", 5, "fix", "--check", "--task-file", self.write("t5/task/task.md", text))

    def test_the_pr_template_passes_once_filled(self):
        self.git("checkout", "-qb", "task/5-fix")
        self.commit("src/a.py")
        text = (SKILL / "assets" / "templates" / "pull-request.md").read_text(encoding="utf-8")
        self.cli("pr-check", "--base", "origin/master", "--body-file", self.write("p.md", text), code=1)
        text = text.replace("<issue>", "5").replace("會過期的記憶：", "會過期的記憶：無 ")
        text = re.sub(r"(AC-\d：)", r"\1`pytest` 3 passed", text)
        self.cli("pr-check", "--base", "origin/master", "--body-file", self.write("p.md", text))
