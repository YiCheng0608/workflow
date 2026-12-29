"""規則對照表：範本的欄位、設成 lessons.table 後的提醒，以及手冊的防再犯步驟。"""

import json
import re
import sys
import unittest

from flow import AC3, Flow, body
from helper import SKILL

TEMPLATE = SKILL / "assets" / "templates" / "guardrails.md"
TABLE = "docs/GUARDRAILS.md"
RULE = "--- | --- | --- |\n"


def lessons_manual():
    return (SKILL / "references" / "close.md").read_text(encoding="utf-8").split("\n## 防再犯\n")[1]


class SecondTime(Flow):
    """照手冊寫的順序記錄先例與這次，這次的單結案時要擋得到。"""
    URLS = {"先例的留言": "https://github.com/o/app/issues/3#issuecomment-1", "這次的留言": "https://github.com/o/app/issues/5#issuecomment-2"}

    def setUp(self):
        super().setUp()
        self.gh["issues"] = [self.issue(5)]
        self.snap()
        self.dispatch()
        head = self.commit("src/a.py", cwd=self.tree())
        self.git("merge", "-q", "--no-ff", "-m", "Merge", "task/5-fix")
        merged = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "origin", "master")
        text = "Closes #5\n\n- 會過期的記憶：無\n"
        self.gh.update(issues=[], merged=[self.pr(9, "task/5-fix", head, text, state="MERGED", mergeCommit={"oid": merged})])
        self.gh["runs"].append(self.run_row(2, merged))
        self.threads.append(self.issue(5, text=body(AC3.replace("[ ]", "[x]")), state="CLOSED"))

    def test_close_catches_it_after_recording_in_the_written_order(self):
        order = re.findall(r"`D lesson record --key <固定字串> --url <([^>]+)>`", lessons_manual())
        self.assertEqual(set(order), set(self.URLS))
        none = self.write("search.json", [])
        for which in order:
            self.cli("lesson", "record", "--key=--no-commit", "--url", self.URLS[which], "--search-file", none)

        def close(code):
            self.snap()
            return self.cli("close", 5, code=code)
        self.by_hand(close, "同類錯誤第二次還沒有檢查：--no-commit")
        self.assertIn(self.URLS["這次的留言"], self.cli("lesson", "list", code=1))


class Table(Flow):
    CONFIG = {"lessons": {"table": TABLE}}

    def setUp(self):
        super().setUp()
        self.commit(TABLE, TEMPLATE.read_text(encoding="utf-8"))
        self.commit("src/a.py", "ok = False\n")
        self.git("push", "-q", "origin", "master")
        self.commit("src/a.py", "ok = True\n")
        self.commit("tests/t.py", "import sys; sys.path[:0] = ['src']; import a; assert a.ok, 'src/a.py：ok 要是 True'\n")

    def prove(self, code=0):
        return self.cli("lesson", "prove", "--key", "k", "--layer", "測試", "--base", "origin/master", "--path", "src/a.py",
                        "--", sys.executable, "-B", "tests/t.py", code=code)

    def add_row(self):
        text = (self.root / TABLE).read_text(encoding="utf-8")
        self.assertEqual(text.count(RULE), 1)
        self.commit(TABLE, text.replace(RULE, RULE + "| ok 要是 True（#5） | 測試 `t` | `tests/t.py` |\n"))

    def test_prove_reminds_until_the_table_is_updated(self):
        note = f"人工核對（不擋）：規則對照表 {TABLE} 沒有更新"
        self.assertIn(note, self.prove())
        self.add_row()
        out = self.prove()
        self.assertIn("綠（", out)
        self.assertNotIn("對照表", out + self.err)

    def test_strict_refuses_until_the_table_is_updated(self):
        self.strict()
        self.git("commit", "-qam", "strict")
        self.prove(1)
        self.assertIn(f"規則對照表 {TABLE} 沒有更新", self.err)
        self.add_row()
        self.assertNotIn("對照表", self.prove() + self.err)


class Template(unittest.TestCase):
    def test_columns_and_maintenance_rules(self):
        text = re.sub(r"<!--.*?-->", "", TEMPLATE.read_text(encoding="utf-8"), flags=re.S)
        self.assertEqual([r for r in text.splitlines() if r.startswith("|")], ["| 規則 | 強制手段 | 檔案 |", "| --- | --- | --- |"])
        rules = text.split("## 維護\n")[1]
        for words in ("只靠人守的規則寫「無」", "檢查落地後，刪掉文件裡被它取代的文字", "錯誤不可能再發生時.*刪掉那一列"):
            self.assertRegex(rules, words)

    def test_the_default_config_does_not_need_a_table(self):
        data = json.loads((SKILL / "assets" / "workflow.default.json").read_text(encoding="utf-8"))
        self.assertFalse(data["lessons"]["table"])


class Manual(unittest.TestCase):
    def setUp(self):
        self.part = dict(re.findall(r"^### (.+)\n((?:(?!### ).*\n)*)", lessons_manual(), re.M))

    def check(self, title, *words):
        for w in words:
            self.assertRegex(self.part[title], w)

    def test_how_to_find_precedents(self):
        self.check("找先例", "git log --all .*-F --grep='", "gh search issues .*--include-prs .* -- '", "--json body,comments",
                   "`reviews` 與 `comments`.*gh api --paginate .*/pulls/", "代理的記憶",
                   r"\| 日期 \| 連結 \| 發生了什麼 \| 當時的處理 \|", "只有這一次：.*`第一次：<固定字串>`.*就停，不寫檢查",
                   "先例只在 commit、Issue 本文、PR 的 review 或行內留言：先在.*留一則")

    def test_how_to_choose_a_layer(self):
        from devflow.lesson import LAYERS
        rows = [r.split("|")[1].strip() for r in self.part["選層"].splitlines() if r.startswith("| ")]
        self.assertEqual(rows[2:], list(LAYERS))
        self.check("選層", "前面每一層各寫一句為什麼做不到", r"\| 架構 \|.*也要配一個測試")

    def test_where_the_check_goes_and_what_it_says(self):
        self.check("寫檢查並證明", "CI 會跑的地方", "失敗訊息要指出哪個檔、違反哪條規則", r"assets/templates/guardrails\.md.*加上這次的規則那一列")


if __name__ == "__main__":
    unittest.main()
