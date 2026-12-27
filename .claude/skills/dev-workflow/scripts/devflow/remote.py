"""會動到遠端的呼叫：git push 推到哪裡、gh api／curl 打哪個端點、GitHub 的 MCP 工具。

只判斷，不執行；看不出目標或內容時當成不行，理由寫怎麼改寫。"""

from __future__ import annotations

import fnmatch
import json
import re

from . import slots
from .util import DevflowError, read_text

API_TAKES = ("-X", "--method", "-H", "--header", "-f", "--raw-field", "-F", "--field", "--input", "-q", "--jq", "-t", "--template",
             "--hostname", "-p", "--preview", "--cache")
VIA_PR = "合併只走 gh pr merge，並先過 devflow.py merge-check"
_GRAPHQL = re.compile(r"merge(?:PullRequest|Branch)|enablePullRequestAutoMerge|enqueuePullRequest|createCommitOnBranch|(?:update|delete)Refs?\b"
                      r"|(?:create|update|delete)(?:BranchProtectionRule|RepositoryRuleset)")
_GRAPHQL_COMMENT = re.compile(r"addComment|updateIssueComment|(?:add|submit|update)PullRequestReview|addDiscussionComment")
_THIS_BRANCH = re.compile(r"symbolic-ref|--abbrev-ref|--show-current")


def options(words: list[str], takes: tuple = ()) -> tuple[list[str], dict[str, list[str]]]:
    """(位置參數, 選項 → 值)；takes 是後面要接值的選項。-XPUT、-iXPUT、-X PUT 都拆得開。"""
    rest, found, i = [], {}, 0
    while i < len(words):
        w = words[i]
        i += 1
        if not w.startswith("-") or w == "-":
            rest.append(w)
            continue
        key, eq, value = w.partition("=")
        if not w.startswith("--") and len(key) > 2:
            for k, letter in enumerate(w[1:], 2):
                key, eq, value = f"-{letter}", "", ""
                if key in takes and w[k:]:
                    eq, value = "=", w[k:].removeprefix("=")
                    break
                if w[k:k + 1] == "=":
                    eq, value = "=", w[k + 1:]
                    break
                if w[k:]:
                    found.setdefault(key, []).append("")
        if not eq and key in takes and i < len(words):
            value = words[i]
            i += 1
        found.setdefault(key, []).append(value)
    return rest, found


def _unquote(text: str) -> str:
    """網址裡的 %2F、%6d 換回字元。"""
    return re.sub(r"%([0-9a-fA-F]{2})", lambda m: chr(int(m[1], 16)), text)


def branch_name(ref: str) -> str:
    return re.sub(r"^(?:refs/)?(?:heads|tags)/", "", ref)


def protected(p, name: str) -> str:
    """name（可含 *）會動到的主線或整合分支；沒有是 ""。"""
    return next((b for b in (p["base_branch"], *p["integration_branches"]) if fnmatch.fnmatchcase(b, branch_name(name))), "")


def is_release(p, name: str) -> bool:
    return bool(re.fullmatch(p["release"]["tag_pattern"], branch_name(name)))


# --- git push

def push(p, args: list[str], at, opts: list[str]) -> str:
    """這個 push 為什麼不行；"" 是可以。at 與 opts 是它執行的目錄與 git 的全域選項。"""
    names, found = options(args, ("--repo", "-o", "--push-option", "--receive-pack", "--exec"))
    refs = names if "--repo" in found else names[1:]

    def has(short: str, *longs: str) -> bool:  # git 收長選項的縮寫
        return short in found or any(len(k) > 3 and x.startswith(k) for k in found for x in longs)

    def ask(*words: str) -> str:
        return slots.git(p, *opts, *words, cwd=at, check=False)

    if has("-f", "--force", "--force-with-lease", "--force-if-includes", "--mirror") or any(r.startswith("+") for r in refs):
        return "禁止強推（含 --force-with-lease、--mirror 與 +refspec）"
    if has("", "--all", "--branches"):
        return "--all 會連主線一起推；寫明 git push <遠端> <自己的分支>"
    known = at.is_dir()
    here = ask("symbolic-ref", "--quiet", "--short", "HEAD") if known else ""
    unsure = "看不出這裡是哪個分支；寫明 git push <遠端> <自己的分支>"
    if not refs and not has("", "--tags"):
        if not known:
            return unsure
        remote = (names[:1] or [ask("config", f"branch.{here}.pushRemote") or ask("config", "remote.pushDefault")
                                or ask("config", f"branch.{here}.remote") or p["remote"]])[0]
        if ask("config", "--type=bool", f"remote.{remote}.mirror") == "true":
            return "這個遠端設了 mirror，會強推全部分支"
        mode = ask("config", "push.default")
        refs = ask("config", "--get-all", f"remote.{remote}.push").splitlines()
        if not refs and mode == "matching":
            return "push.default 是 matching，會連主線一起推；寫明 git push <遠端> <自己的分支>"
        refs = refs or [mode in ("upstream", "tracking") and ask("config", f"branch.{here}.merge") or here]
        if any(r.startswith("+") for r in refs):
            return "這個遠端設定的 push refspec 是強推"
    delete = has("-d", "--delete")
    for r in refs:
        source, colon, target = r.partition(":")
        if colon and not source and not target:
            return "「:」會推全部同名分支，包含主線；寫明自己的分支"
        target = target if colon else source
        if target in ("HEAD", "@") or _THIS_BRANCH.search(target):
            if not known:
                return unsure
            target = here
        elif re.search(r"[$`]", target):
            if not known or protected(p, here or " "):
                return "推送目標是變數，而這裡是主線或看不出分支；寫明分支名稱"
            continue
        if (delete or colon and not source) and is_release(p, target):
            return "推上後的發佈 tag 不移動、不刪；要修正就打下一個"
        if hit := target and protected(p, target):
            return f"{hit} 只收 PR，不直接推"
    return ""


def subtree(p, args: list[str], at, opts: list[str]) -> str:
    """git subtree push <遠端> <本機 commit>:<分支>；和 git push 同樣的規則。"""
    names, _ = options(args, ("-P", "--prefix", "-m", "--message", "-b", "--branch", "--annotate", "--onto"))
    return push(p, names[1:], at, opts) if names[:1] == ["push"] else ""


def release_delete(p, tag: str, found: dict) -> str:
    """gh release delete 加 --cleanup-tag 會連遠端 tag 一起刪；不加只刪 release。"""
    if found.get("--cleanup-tag", ["false"])[-1].lower() in ("false", "f", "0"):
        return ""
    if is_release(p, tag) or re.search(r"[$`]", tag):
        return "--cleanup-tag 會刪掉推上的發佈 tag；tag 不移動、不刪，要修正就打下一個"
    return ""


# --- gh api、curl

class Body:
    """送出的欄位；值讀不到是 None，整份讀不到時 readable 是 False。"""

    def __init__(self, found: dict, resolve):
        self.fields: dict[str, str | None] = {}
        self.readable, self.text = True, []
        for key in ("-f", "--raw-field", "-F", "--field"):
            for pair in found.get(key, []):
                name, _, value = pair.partition("=")
                if value.startswith("@"):
                    value = self._read(resolve, value[1:])
                self.fields[name] = value
        for name in found.get("--input", []):
            try:
                doc = json.loads(self._read(resolve, name) or "")
                self.fields.update({k: v if isinstance(v, str) else json.dumps(v) for k, v in doc.items()})
            except (ValueError, AttributeError):
                self.readable = False

    @staticmethod
    def _read(resolve, name: str) -> str | None:
        path = resolve(name) if name and name != "-" else None
        try:
            return read_text(path, "內容") if path and path.is_file() else None
        except DevflowError:
            return None

    def branch(self) -> str | None:
        """寫到哪個分支；"" 是沒寫（預設分支），None 是看不出。"""
        value = self.fields.get("branch", "") if self.readable else None
        return None if value is None or re.search(r"[$`]", value) else value


def rest(p, method: str, where: str, body: Body) -> tuple[str, str]:
    """(為什麼不行, 讀不到的留言本文)；都沒有是 ("", "")。"""
    if method in ("GET", "HEAD"):
        return "", ""
    path = re.sub(r"/{2,}", "/", _unquote(re.sub(r"^https?://[^/]+/(?:api/v3/)?", "", where).partition("?")[0])).strip("/")
    if re.search(r"pulls/[^/]+/merge$|/merges$|/merge-upstream$", path, re.I):
        return VIA_PR, ""
    if m := re.search(r"/git/refs?/(.+)$", path, re.I):
        name = m[1]
        if re.search(r"[$`{]", name) or protected(p, name):
            return f"{protected(p, name) or '看不出是哪個分支，主線'} 只收 PR，不用 API 改或刪", ""
        if name.startswith("tags/") and is_release(p, name):
            return "發佈 tag 不移動、不刪；要修正就打下一個", ""
        if method != "DELETE" and (not body.readable or (body.fields.get("force", "false") or "?").lower() != "false"):
            return "禁止強推（API 的 force）", ""
    if re.search(r"/contents/", path, re.I):
        branch = body.branch()
        if not branch or protected(p, branch):
            return f"用 API 改檔要寫明 branch，而且不是 {p['base_branch']}：主線只收 PR", ""
    if re.search(r"/rulesets(?:/|$)|/branches/[^/]+/(?:protection|rename)", path, re.I):
        return "GitHub 的主線規則由使用者改", ""
    if re.search(r"/comments(?:/\d+)?$|/reviews(?:/\d+(?:/events)?)?$", path, re.I) or (
            re.search(r"/(?:issues|pulls)(?:/[^/]+)?$", path, re.I) and ("body" in body.fields or not body.readable)):
        return "", "留言用 gh issue comment／gh pr comment --body-file，本文用 gh issue edit／gh pr edit --body-file"
    return "", ""


def graphql(body: Body) -> tuple[str, str]:
    texts = list(body.fields.values())
    query = (body.fields.get("query") or "").strip()
    if not body.readable or None in texts or re.match(r"\$\(|\$\{?\w+\}?$|`", query):
        return "graphql 的內容看不到，不能確認沒有合併或改主線；把 query 直接寫在 -f query='…'", ""
    whole = "\n".join(texts)
    if _GRAPHQL.search(whole):
        return "合併、改分支與主線規則不走 graphql；" + VIA_PR, ""
    return "", "留言不走 graphql" if _GRAPHQL_COMMENT.search(whole) else ""


def api(p, words: list[str], resolve) -> tuple[str, str]:
    """gh api <words>。"""
    names, found = options(words, API_TAKES)
    where = names[0] if names else ""
    body = Body(found, resolve)
    if re.search(r"(?:^|/)graphql/?$", where, re.I):
        return graphql(body)
    sends = {"-f", "-F", "--field", "--raw-field", "--input"} & set(found)
    method = (found.get("-X", []) + found.get("--method", []) or ["POST" if sends else "GET"])[-1].upper()
    if re.search(r"[$`]", method):
        method = "PUT"
    return rest(p, method, where, body)


def http(p, words: list[str]) -> str:
    """curl、wget、httpie 直接打 GitHub API；本文不解析，寫入一律要能從網址判斷。"""
    urls = [w for w in words if re.search(r"api\.github\.com|/api/v3/|/api/graphql", w)]
    if not urls:
        return ""
    text = " ".join(words)
    m = re.search(r"(?:-[a-zA-Z]*X\s*|--request[ =]|--method[ =]|(?<=\s)|^)(GET|HEAD|POST|PUT|PATCH|DELETE)\b", text)
    sends = any(re.match(r"-[a-zA-Z]*[dFT]|--(?:data|json|form|upload-file|post|body)", w) for w in words)
    method = m[1] if m else "POST" if sends else "GET"
    body = Body({}, None)
    body.readable = False
    for url in urls:
        if re.search(r"/graphql/?$", url) and method != "GET":
            return graphql(body)[0]
        why, unread = rest(p, method, url, body)
        if why or unread:
            return why or unread
    return ""


# --- MCP

def mcp(p, tool: str, given: dict) -> str:
    """GitHub 的 MCP 工具；名稱各家不同，看工具名與輸入的欄位。"""
    name = re.sub(r"[-_.]", "", re.split(r"__|\.", tool)[-1]).lower()
    if re.match(r"merge(?:pull|pr|branch|mergerequest|mr)|(?:enable|set)\w*automerge|enqueuepullrequest", name):
        return VIA_PR
    if not ("github" in tool.lower() or "repo" in given):
        return ""
    branch = str(given.get("branch") or given.get("ref") or "")
    if re.match(r"pushfiles|createorupdatefiles?|deletefile|createcommit|commitfiles?", name) and (not branch or protected(p, branch)):
        return f"用 MCP 改檔要寫明 branch，而且不是 {p['base_branch']}：主線只收 PR"
    if re.match(r"(?:update|delete)(?:ref|branch|tag)", name) and (given.get("force") or not branch or protected(p, branch) or is_release(p, branch)):
        return "主線與發佈 tag 不用 MCP 改或刪，也不強推"
    return ""
