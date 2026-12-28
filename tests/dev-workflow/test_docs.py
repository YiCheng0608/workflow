"""文件寫的命令、連結與模板都要能用。"""

import re
import shlex
import unittest

from flow import Flow
from helper import SKILL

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

    def test_frontmatter(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        head = text.split("---\n")[1]
        self.assertRegex(head, r"^name: dev-workflow\ndescription: .{50,1024}\n$")
        self.assertLess(len(text.splitlines()), 120)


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
