"""規則對照表：範本的欄位、設成 lessons.table 後的提醒，以及手冊的防再犯步驟。"""

import json
import re
import sys
import unittest

from flow import Flow
from helper import SKILL

TEMPLATE = SKILL / "assets" / "templates" / "guardrails.md"
TABLE = "docs/GUARDRAILS.md"
RULE = "--- | --- | --- |\n"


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
        text = (SKILL / "references" / "close.md").read_text(encoding="utf-8").split("\n## 防再犯\n")[1]
        self.part = dict(re.findall(r"^### (.+)\n((?:(?!### ).*\n)*)", text, re.M))

    def check(self, title, *words):
        for w in words:
            self.assertRegex(self.part[title], w)

    def test_how_to_find_precedents(self):
        self.check("找先例", "git log --all", "gh search issues .*--include-prs", "--json comments", "代理的記憶",
                   r"\| 日期 \| 連結 \| 發生了什麼 \| 當時的處理 \|", "只有一次：.*就停，不寫檢查.*`第一次：<固定字串>`")

    def test_how_to_choose_a_layer(self):
        from devflow.lesson import LAYERS
        rows = [r.split("|")[1].strip() for r in self.part["選層"].splitlines() if r.startswith("| ")]
        self.assertEqual(rows[2:], list(LAYERS))
        self.check("選層", "前面每一層各寫一句為什麼做不到", r"\| 架構 \|.*也要配一個測試")

    def test_where_the_check_goes_and_what_it_says(self):
        self.check("寫檢查並證明", "CI 會跑的地方", "失敗訊息要指出哪個檔、違反哪條規則", r"assets/templates/guardrails\.md")


if __name__ == "__main__":
    unittest.main()
