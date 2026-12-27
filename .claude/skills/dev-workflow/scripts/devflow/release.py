"""發布與回退：只檢查與記錄，部署命令由設定提供、印出來由統籌執行。

--status 是動作前剛讀到的正式環境狀態（JSON）：
  {"at": ISO 時間, "running_jobs": ["…"], "schema": "current"｜"behind"｜"ahead", "readback": {"tag", "commit"}?}"""

from __future__ import annotations

import re
import shlex
from datetime import datetime
from pathlib import Path

from . import authorize, close, coordinator, dispatch, slots, snapshot
from .util import OK, REFUSED, SETUP, USAGE, DevflowError, append_lines, by_hand, epoch, iso, read_json, read_lines, read_text, remind, run

FILE, EVIDENCE = "releases.jsonl", "release-evidence.jsonl"


def history(logs) -> list[dict]:
    rows, bad = read_lines(logs / FILE)
    if bad:
        raise DevflowError(f"{logs / FILE} 第 {bad[0]} 列讀不懂", SETUP)
    return rows


def versions(logs) -> list[dict]:
    """部署成功的版本，由新到舊、不重複；第一個是現行。"""
    out: list[dict] = []
    for r in reversed([r for r in history(logs) if r["result"] == "ok"]):
        if r["tag"] not in {x["tag"] for x in out}:
            out.append(r)
    return out


def status(p, path: str | None, now: float) -> dict:
    if not path:
        raise DevflowError("要 --status：剛讀到的正式環境狀態（執行中的 job、schema）", SETUP)
    doc = read_json(Path(path), "正式環境狀態")
    at = epoch(doc.get("at")) if isinstance(doc, dict) else None
    if at is None or not -60 <= now - at <= p["snapshot_max_age_minutes"] * 60:
        raise DevflowError(f"未查完：正式環境狀態要在 {p['snapshot_max_age_minutes']} 分鐘內讀到（at）", SETUP)
    return doc


def window(p, now: float) -> list | None:
    """禁止部署的時段；頭尾兩秒都算在內。"""
    when = datetime.fromtimestamp(now, p.tz)
    if p["release"]["forbidden_weekdays_only"] and when.weekday() >= 5:
        return None
    return next((w for w in p["release"]["forbidden_windows"] if f"{w[0]}:00" <= f"{when:%H:%M:%S}" <= f"{w[1]}:00"), None)


def tag_problems(p, snap, tag: str, remote_file: str | None) -> tuple[list[str], str, list[str]]:
    """(會擋的, commit, 人工核對的)；會擋的和 stock-lab 的 deploy.sh 相同：遠端有、和本機同一個、commit 自己的 CI 綠。"""
    out, soft = [], []
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", tag):
        return [f"tag 名稱只能有英數字、_、.、-：{tag}"], "", []
    if not re.fullmatch(p["release"]["tag_pattern"], tag):
        soft.append(f"tag 名稱不符 {p['release']['tag_pattern']}：{tag}")
    kind = slots.git(p, "cat-file", "-t", f"refs/tags/{tag}", check=False)
    commit = slots.git(p, "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}", check=False)
    if not commit:
        return [f"本機沒有 tag {tag}：git fetch {p['remote']} tag {tag}"], "", []
    if kind != "tag":
        soft.append(f"{tag} 不是 annotated tag")
    ask = shlex.join(["git", "ls-remote", p["remote"], f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"])
    if not remote_file:
        out.append(f"要 --remote-tag：遠端 tag 的讀回（{ask}）")
    else:
        listed = dict(reversed(l.split("\t", 1)) for l in read_text(Path(remote_file), "遠端 tag").splitlines() if "\t" in l)
        if listed.get(f"refs/tags/{tag}") != slots.git(p, "rev-parse", f"refs/tags/{tag}") or listed.get(f"refs/tags/{tag}^{{}}", commit) != commit:
            out.append(f"遠端的 {tag} 和本機不同或不存在；推上後的 tag 不移動、不刪")
    if not slots.is_ancestor(p, commit, p.base_ref):
        soft.append(f"{tag} 的 commit 不在 {p.base_ref}")
    if why := close.own_ci(snap, None, commit):
        out.append(f"{tag}：{why}")
    if dispatch.base_ci(p, snap, p["base_branch"])[0] == "red":
        soft.append(f"{p['base_branch']} 最新的 CI 是紅的")
    return out, commit, soft


def fill(argv: list[str], tag: str, commit: str) -> str:
    return shlex.join(a.replace("{tag}", tag).replace("{commit}", commit) for a in argv)


def cmd_check(args) -> int:
    p = args.p()
    r = p["release"]
    with coordinator.acting(p, args) as (logs, me):
        done = versions(logs)
        tag = args.tag
        if args.rollback:
            if not done:
                raise DevflowError("沒有部署紀錄，不知道現行版本")
            if tag not in {v["tag"] for v in done[1:]}:
                raise DevflowError(f"只能回退到部署過的版本：{'、'.join(v['tag'] for v in done[1:]) or '（沒有前一版）'}")
        command = (r["rollback_command"] if args.rollback and r["rollback_command"] else r["deploy_command"])
        if not command:
            raise DevflowError("release.deploy_command 沒有設", SETUP)
        if args.rollback:  # 部署過的版本當時已查過 CI；主線紅或 GitHub 讀不到都不擋回退
            soft = []
            commit = next(v["commit"] for v in done if v["tag"] == tag)
            now_at = slots.git(p, "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}", check=False)
            out = [] if now_at == commit else [f"本機的 {tag} 是 {now_at[:7] or '（沒有）'}，部署紀錄是 {commit[:7]}"]
        else:
            out, commit, soft = tag_problems(p, snapshot.load(p, args.now).need(), tag, args.remote_tag)
        checkout = p.path("release_dir")
        if checkout:
            got = run([p.tool("git"), "status", "--porcelain"], cwd=checkout) if checkout.is_dir() else None
            if got is None or got.returncode:
                out.append(f"發佈 checkout 讀不了：{checkout}")
            elif got.stdout.strip():
                out.append(f"發佈 checkout 有沒 commit 的改動：{checkout}")
        if w := window(p, args.now):
            out.append(f"{w[0]}～{w[1]} 不能部署")
        state = {}
        if r["blocking_jobs"] or r["schema_command"]:
            state = status(p, args.status, args.now)
        if r["blocking_jobs"]:
            jobs = state.get("running_jobs")
            if not isinstance(jobs, list):
                out.append("未查完：--status 沒有 running_jobs")
            elif busy := [j for j in jobs if j in r["blocking_jobs"]]:
                out.append(f"{'、'.join(busy)} 在執行，等它跑完")
        if r["schema_command"]:
            schema = state.get("schema")
            if schema == "behind":
                out.append("schema 落後：先備份並驗證（release backup-check），用新版程式升級，再重跑這個檢查"
                           + (f"；備份：{fill(r['backup_command'], tag, commit)}" if r["backup_command"] else ""))
            elif schema == "ahead":
                out.append("schema 比這個版本新，migration 不會倒退：從升級前的備份還原（要本人授權 delete-official-data），再部署")
            elif schema != "current":
                out.append("未查完：--status 的 schema 要是 current、behind 或 ahead")
        notes = by_hand(p, out, soft)
        if out:
            raise DevflowError(f"不能{'回退' if args.rollback else '部署'} {tag}，正式環境沒有動：\n- " + "\n- ".join(out))
        if r["needs_user_approval"]:
            authorize.use(p, logs, "external-operation", f"deploy {tag}", args.now, "部署")
        append_lines(logs / EVIDENCE, [{"tag": tag, "commit": commit, "rollback": args.rollback, "at": iso(args.now), "by": me, "config": p.digest()}])
    remind(notes)
    print(fill(command, tag, commit))
    if r["readback_command"]:
        print("部署後讀回：" + fill(r["readback_command"], tag, commit))
    print("讀回後跑 release record")
    return OK


def cmd_record(args) -> int:
    p = args.p()
    with coordinator.acting(p, args) as (logs, me):
        rows, _ = read_lines(logs / EVIDENCE)
        checked = next((r for r in reversed(rows) if r["tag"] == args.tag), None)
        if not checked:
            raise DevflowError(f"{args.tag} 沒有過 release check")
        if args.result == "ok":
            back = status(p, args.status, args.now).get("readback") or {}
            if back.get("tag") != args.tag or back.get("commit") != checked["commit"]:
                raise DevflowError(f"讀回的版本是 {back.get('tag')}／{back.get('commit')}，不是 {args.tag}／{checked['commit']}；不記成功")
        append_lines(logs / FILE, [{"tag": args.tag, "commit": checked["commit"], "result": args.result, "rollback": checked["rollback"],
                                    "url": args.url or "", "at": iso(args.now), "by": me}])
        found = versions(logs)
    if args.result != "ok":
        print(f"{args.tag} 部署失敗已記；修好用同一個 tag 重跑，或回退到 {found[0]['tag'] if found else '前一版'}")
        return OK
    print(f"現行 {found[0]['tag']}；保留前一版 {found[1]['tag'] if len(found) > 1 else '（沒有）'}")
    old = [v["tag"] for v in found[2:]]
    if old:
        print(f"可清的舊版：{'、'.join(old)}")
        for t in old if p["release"]["cleanup_command"] else []:
            print("  " + fill(p["release"]["cleanup_command"], t, ""))
    return OK


def cmd_backup(args) -> int:
    """新備份驗過才列出可以刪的舊備份；不替你刪。"""
    p = args.p()
    folder = p.path("backup_dir")
    if not folder:
        raise DevflowError("paths.backup_dir 沒有設", SETUP)
    new = folder / args.name
    if not re.fullmatch(r"pre-[A-Za-z0-9._-]+", args.name) or not new.is_dir() or new.is_symlink():
        raise DevflowError(f"沒有部署前備份 {new}（目錄名 pre-<tag>-<日期>）")
    kept, why = close.sums(new)
    if why:
        raise DevflowError(f"新備份還沒驗過，舊的不能刪：{why}")
    print(f"備份驗過：{new}（{len(kept)} 個檔）")
    for x in sorted(folder.glob("pre-*")):
        if x.is_dir() and x != new:
            print(f"舊的部署前備份，可以刪：{x}")
    return OK


def cmd_list(args) -> int:
    found = versions(args.p().logs)
    for label, v in zip(["現行", "前一版"], found):
        print(f"{label} {v['tag']} {v['commit'][:7]} {v['at']}")
    if not found:
        print("沒有部署紀錄")
    return OK if found else REFUSED


def register(sub) -> None:
    c = sub.add_parser("release", help="發布與回退的檢查、紀錄")
    s = c.add_subparsers(dest="sub", required=True)
    x = s.add_parser("check", help="能不能部署；過了才印部署命令")
    x.add_argument("tag")
    x.add_argument("--rollback", action="store_true", help="回退到部署過的版本")
    x.add_argument("--remote-tag", help="git ls-remote 的輸出檔")
    x.add_argument("--status", help="正式環境狀態 JSON")
    x.add_argument("--session")
    x.set_defaults(run=cmd_check)
    x = s.add_parser("record", help="讀回後記錄結果")
    x.add_argument("tag")
    x.add_argument("--result", choices=("ok", "failed"), required=True)
    x.add_argument("--status")
    x.add_argument("--url", help="部署留言")
    x.add_argument("--session")
    x.set_defaults(run=cmd_record)
    x = s.add_parser("backup-check", help="驗新的部署前備份，列出可刪的舊備份")
    x.add_argument("name")
    x.set_defaults(run=cmd_backup)
    s.add_parser("list", help="現行與前一版").set_defaults(run=cmd_list)
