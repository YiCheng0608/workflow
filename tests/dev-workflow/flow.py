"""流程測試共用：假的 GitHub 資料、匯入快照、一個已開始的統籌。"""

import json

from helper import NOW, Sandbox

MARK = "<!-- dev-workflow:coordinator -->"
FETCHED = "2026-12-28T01:55:00Z"  # NOW 的 5 分鐘前
AC3 = "\n".join(f"- [ ] AC-{n}：跑測試 test_{n}" for n in (1, 2, 3))


def body(ac=AC3, deps="無"):
    return (f"## 目標\n\n修好 X\n\n## 範圍\n\n包含：a\n不做：無\n\n## 驗收條件\n\n{ac}\n\n"
            f"## 依賴與注意\n\n依賴的任務／資料：{deps}\n驗證方式：單元測試\n")


class Flow(Sandbox):
    NAME = "app"
    CONFIG = {}
    BASE = {"dispatch": {"backend": "git", "host_min_gb": 0, "remote_must_be_fresh_minutes": 60},
            "review": {"product_paths": ["src/", "!*.test.*"], "high_risk_paths": ["ops/"], "screenshot_paths": ["src/ui/"],
                       "outbound_patterns": ["SECRET-\\d+"]}}

    def setUp(self):
        super().setUp()
        config = {**self.BASE, **{k: ({**self.BASE.get(k, {}), **v} if isinstance(v, dict) else v) for k, v in self.CONFIG.items()}}
        self.repo(self.box / "專 案", config)
        self.env["DEVFLOW_SESSION"] = "coord-1"
        self.comment_id = 1000000
        self.gh = {"issues": [], "prs": [], "merged": [], "runs": [self.run_row(1, self.git("rev-parse", "HEAD"))]}
        self.threads = [self.issue(1, "治理", "治理單")]
        self.cli("coordinator", "start", "--terminal", "term_a")

    # --- 兩種模式
    def strict(self, on=True):
        f = self.root / ".devflow" / "workflow.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        data["strict"] = on
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def by_hand(self, call, *notes, code=1):
        """stock-lab 只靠人守的規則：同一個動作嚴格模式拒絕，預設提醒並照做。call 收預期的 exit 碼。"""
        self.strict()
        self.err = ""
        text = (call(code) or "") + self.err
        for note in notes:
            self.assertIn(note, text)
        self.strict(False)
        out = call(0)
        for note in notes:
            self.assertIn(note, "".join(x for x in out.splitlines(True) if x.startswith("人工核對（不擋）：")))
        return out

    # --- 假的 GitHub 資料
    def comment(self, number, text, mark=False, at="2026-12-28T01:30:00Z", where="issues", by="OWNER"):
        self.comment_id += 1
        return {"body": text + (f"\n\n{MARK}" if mark else ""), "createdAt": at, **({"authorAssociation": by, "author": {"login": f"{by.lower()}-1"}} if by else {}),
                "url": f"https://github.com/o/{self.NAME}/{where}/{number}#issuecomment-{self.comment_id}"}

    def issue(self, number, title="[任務] x", text=None, comments=(), state="OPEN", **more):
        return {"number": number, "title": title, "state": state, "url": f"https://github.com/o/{self.NAME}/issues/{number}",
                "body": body() if text is None else text, "labels": [], "comments": list(comments), **more}

    def checks(self, **result):
        return [{"name": n, "workflowName": "CI", "status": "COMPLETED", "conclusion": result.get(n, "SUCCESS"),
                 "startedAt": "2026-12-28T01:00:00Z", "detailsUrl": f"https://github.com/o/{self.NAME}/actions/runs/{i}/job/1"}
                for i, n in enumerate(("required", "pr"), 70)]

    def pr(self, number, branch, head, text="", comments=(), **more):
        return {"number": number, "title": "pr", "state": "OPEN", "url": f"https://github.com/o/{self.NAME}/pull/{number}", "body": text,
                "labels": [], "headRefName": branch, "headRefOid": head, "baseRefName": "master", "isDraft": False,
                "mergeStateStatus": "CLEAN", "statusCheckRollup": self.checks(), "mergeCommit": None, "comments": list(comments), **more}

    def run_row(self, n, sha, conclusion="success", branch="master"):
        return {"databaseId": n, "headSha": sha, "status": "completed", "conclusion": conclusion, "headBranch": branch}

    def snap(self, now=NOW, fetched=FETCHED, code=0):
        args = []
        for key, rows in self.gh.items():
            args += [f"--{key}", self.write(f"gh/{key}.json", rows)]
        for i, t in enumerate(self.threads):
            args += ["--thread", self.write(f"gh/t{i}.json", t)]
        return self.cli("snapshot", "import", *args, "--fetched-at", fetched, code=code, now=now)

    # --- 專案裡的工作
    def commit(self, path, text="x\n", message="改動", cwd=None):
        f = (cwd or self.root) / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        self.git("add", "-A", cwd=cwd)
        self.git("commit", "-qm", message, cwd=cwd)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def task_file(self, number=5, whitelist="`src/a.py`", count=3):
        return self.write(f"tasks/t{number}/task/task.md",
                          f"# 任務 #{number}\n\n- Issue：https://github.com/o/{self.NAME}/issues/{number} （AC 共 {count} 條）\n\n"
                          f"## 要做的事\n\n- 改 a\n\n## 白名單（可改的檔）\n\n{whitelist}\n\n## 驗證\n\n單元測試\n\n## 回報\n\n開工留言\n")

    def dispatch(self, number=5, slug="fix", *more, **kw):
        return self.cli("dispatch", number, slug, "--task-file", self.task_file(number, *([kw.pop("whitelist")] if "whitelist" in kw else [])), *more, **kw)

    def tree(self, number=5, slug="fix"):
        return self.root.parent / f"{self.root.name}-worktrees" / f"task-{number}-{slug}"

    @property
    def logs(self):
        return self.home / "app-data" / "logs"

    def lines(self, name):
        f = self.logs / name
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    SCREEN = {"result": {"terminal": {"source": "screen", "tail": ["> 可以輸入"], "tailRows": []}}}
    PROMPT = {"result": {"terminal": {"source": "screen", "tail": ["Do you want to", "proceed?"],
                                      "tailRows": [{"wrapped": False, "trailingSpaces": 1}, {"wrapped": True}]}}}
