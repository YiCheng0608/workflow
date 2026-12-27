"""研究循環：下一步開什麼、比對重複、登記、逐段判定、結論用字。

題目索引（paths.research_index，進 Git）：
  {"entries": [{"id", "kind"（假設｜資料｜工具｜診斷｜不登記）, "round", "mechanism", "data", "params",
                "state", "issues": [], "papers": [], "judge"（1｜2）, "segments": {"探索段"｜"驗證段": {…}},
                "reopen": [{"n", "text", "at_least"?}], "no_reopen"?}]}
比的是機制：research.synonyms 把兩邊的字換成概念；名稱、代號、參數不比，改名或調參仍是同一題。"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from statistics import NormalDist

from . import coordinator, slots, snapshot, talk
from .util import OK, REFUSED, SETUP, USAGE, DevflowError, by_hand, epoch, first_line, iso, one_line, read_json, read_text, remind, write_json

NEW, REPEAT, SUSPECT = 0, 1, 3
PRODUCT_FIRST, FULL, STOP = 10, 11, 12
RARE, SHARED = 10, 2  # 出現在 10 筆以內的概念一個就算疑似；否則要共用 2 個
KINDS = ("假設", "資料", "工具", "診斷")
EXPLORE, VALIDATE = "探索段", "驗證段"
OPEN_STATE, RUNNING, PASSED_FIRST = "已登記，還沒有結果", "執行中", "探索通過"
PASS = "通過"
FOUR = ("每種結果改變什麼決定", "對照組", "重複比對", "定義、耗時上限與停止條件")
_PAPER = re.compile(r"\b([A-Z][a-zà-ÿ]+)\b[^()\d。；]{0,80}?[ (（]((?:19|20)\d\d)\b")


def path(p) -> Path:
    found = p.path("research_index")
    if not found:
        raise DevflowError("paths.research_index 沒有設", SETUP)
    return found


def index(p) -> dict:
    if not path(p).is_file():
        return {"entries": []}
    doc = read_json(path(p), "題目索引")
    rows = doc.get("entries") if isinstance(doc, dict) else None
    ok = isinstance(rows, list) and all(
        isinstance(e, dict) and all(isinstance(e.get(k), str) and e[k] for k in ("id", "kind", "mechanism", "state")) for e in rows)
    if not ok or len({e["id"] for e in rows}) != len(rows):
        raise DevflowError(f"題目索引的每筆要有不重複的 id 與 kind、mechanism、state：{path(p)}", SETUP)
    return doc


@lru_cache(maxsize=None)
def _word(term: str) -> re.Pattern:
    # 英數開頭的整字比，複數算同一個字；結尾不是英數的（例如 52 週）不看後面
    end = "(?:s|(?![a-z0-9]))" if re.search(r"[a-z0-9]$", term) else ""
    return re.compile(rf"(?<![a-z0-9]){re.escape(term)}{end}")


def concepts(p, text: str) -> frozenset:
    low = (text or "").lower()

    def has(term: str) -> bool:
        term = term.lower()
        return term in low and (not re.match(r"[a-z0-9]", term) or bool(_word(term).search(low)))
    return frozenset(name for name, terms in p["research"]["synonyms"].items() if any(has(t) for t in terms))


def papers(text: str) -> set[str]:
    return {f"{a} {y}" for a, y in _PAPER.findall(text)}


def ids_rounds(entries: list[dict]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for e in entries:
        if isinstance(e.get("round"), int):
            out.setdefault(e["round"], []).append(e)
    return out


def finished(e: dict) -> bool:
    return e["kind"] != "假設" or e["state"] not in (OPEN_STATE, RUNNING, PASSED_FIRST)


def dry_rounds(entries: list[dict]) -> int:
    """最近連續幾輪跑完都沒有通過；沒有登記的一輪也算一輪。"""
    n = 0
    for _, rows in sorted(ids_rounds(entries).items(), reverse=True):
        if not all(finished(e) for e in rows):
            continue
        if any(e["state"] == PASS for e in rows):
            break
        n += 1
    return n


def cumulative(entries: list[dict], upto: int) -> int:
    return sum(e["kind"] == "假設" and (e.get("round") or 0) <= upto for e in entries)


def threshold(p, count: int) -> float:
    r = p["research"]
    if count <= r["correction_after"]:
        return r["base_t"]
    return NormalDist().inv_cdf(1 - r["base_alpha"] / count)


def topic_problems(topic) -> list[str]:
    if not isinstance(topic, dict):
        return ["不是 JSON 物件"]
    known = {"title", "kind", "mechanism", "data", "keywords", "params", "literature", "continues", "reopen", "not_same", "decision"}
    out = [f"不認得的欄位 {k}" for k in topic if k not in known]
    out += [f"缺 {k}" for k in ("title", "mechanism", "data") if not isinstance(topic.get(k), str) or not topic[k].strip()]
    if topic.get("kind") not in KINDS:
        out.append(f"kind 要是 {'、'.join(KINDS)} 其中一個")
    words = topic.get("keywords")
    if not isinstance(words, list) or len({w for w in words if isinstance(w, str) and len(w) > 1}) < 2:
        out.append("keywords 至少 2 個（中文、英文或文獻的名稱）")
    lit = topic.get("literature") or []
    if not isinstance(lit, list) or not all(isinstance(x, str) and papers(x) for x in lit):
        out.append('literature 每筆要讀得出作者與年，例如 "Huang (2015)"')
    for key, need in (("reopen", ("id", "n", "evidence")), ("not_same", ("id", "why"))):
        value = topic.get(key) or []
        if not isinstance(value, list) or not all(isinstance(x, dict) and all(x.get(k) for k in need) for x in value):
            out.append(f"{key} 的每筆要有 {'、'.join(need)}")
    c = topic.get("continues")
    if c and not (isinstance(c, dict) and c.get("id") and c.get("segment") in (EXPLORE, VALIDATE)):
        out.append(f"continues 要有 id 與 segment（{EXPLORE} 或 {VALIDATE}）")
    return out


def reopened(p, claim: dict, e: dict) -> tuple[bool, str]:
    wanted = next((c for c in e.get("reopen") or [] if c.get("n") == claim["n"]), None)
    if wanted is None:
        return False, f"索引沒有第 {claim['n']} 項重開條件"
    for name, least in (wanted.get("at_least") or {}).items():
        value = (claim.get("measured") or {}).get(name)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value < least:
            return False, f"{name} 要 ≥ {least}，你給 {value}"
    m = re.fullmatch(rf"https://github\.com/{re.escape(p['github_repo'])}/(?:issues|pull)/(\d+)(?:#[\w-]+)?", str(claim["evidence"]).strip())
    if not m:
        return False, "evidence 要是一個本 repo 的 Issue、PR 或留言連結"
    if int(m[1]) in (e.get("issues") or []):
        return False, f"#{m[1]} 是原單自己，不是新的憑據"
    return True, f"符合第 {claim['n']} 項「{wanted['text']}」，憑 {claim['evidence']}"


def continued(p, claim: dict, topic: dict, e: dict) -> tuple[bool, str]:
    if not concepts(p, topic["mechanism"]) <= concepts(p, e["mechanism"]):
        return False, "機制和登記的不同，不是它的下一段"
    ok = e["kind"] == "假設" and e["state"] == (OPEN_STATE if claim["segment"] == EXPLORE else PASSED_FIRST)
    return ok, f"{e['id']} 現在是「{e['state']}」，{'接著跑' if ok else '不能跑'}{claim['segment']}"


def compare(p, topic, entries: list[dict]) -> tuple[int, list[str]]:
    if wrong := topic_problems(topic):
        return USAGE, ["判不了：" + "；".join(wrong)]
    if entries and not p["research"]["synonyms"]:
        return USAGE, ["判不了：research.synonyms 是空的，舊題永遠比不到；先補同義詞"]
    has = {e["id"]: concepts(p, e["mechanism"]) for e in entries}
    if blind := [i for i, found in has.items() if not found]:
        return USAGE, [f"判不了：索引的 {'、'.join(blind[:5])} 讀不出機制，在 research.synonyms 補同義詞"]
    by_id = {e["id"]: e for e in entries}
    claims = {c["id"]: c for c in topic.get("reopen") or []}
    named = set(claims) | ({topic["continues"]["id"]} if topic.get("continues") else set())
    if unknown := sorted(named - set(by_id)):
        return USAGE, [f"判不了：索引沒有 {'、'.join(unknown)}"]
    out = []
    if c := topic.get("continues"):
        ok, why = continued(p, c, topic, by_id[c["id"]])
        if ok:
            return NEW, [f"放行，同一個假設的下一段：{why}"]
        out.append(f"不是可以接著跑的下一段：{why}")
    decision = topic.get("decision") or ""
    if decision:
        try:
            talk.comment_url(p, decision)
        except DevflowError:
            out.append("decision 不是本 repo 的留言連結，不採")
            decision = ""
    main = topic["mechanism"] + (" " + topic["data"] if topic["kind"] == "資料" else "")
    core = concepts(p, main)
    wide = core | concepts(p, " ".join(topic["keywords"]))
    cited = papers(" ; ".join(topic.get("literature") or []))
    spread = Counter(c for found in has.values() for c in found)
    different = {d["id"]: d["why"] for d in topic.get("not_same") or []}
    left = {REPEAT: 0, SUSPECT: 0}
    for e in entries:
        same = wide & has[e["id"]]
        rare = [c for c in same if spread[c] <= RARE]
        paper = cited & set(e.get("papers") or [])
        if e["id"] in named or (core and core <= has[e["id"]]):
            verdict = REPEAT
        elif rare or len(same) >= SHARED or paper:
            verdict = SUSPECT
        else:
            continue
        ok, why = False, ""
        if e["id"] in claims:
            ok, why = reopened(p, claims[e["id"]], e)
        elif verdict == REPEAT and not e.get("reopen") and decision:
            ok, why = True, f"索引沒有記重開條件，統籌決定 {decision}"
        elif verdict == SUSPECT and e["id"] in different:
            ok, why = True, f"已說明不同：{different[e['id']]}"
        left[verdict] += not ok
        out.append(f"{'重複' if verdict == REPEAT else '疑似'}：{e['id']}［{e['state']}］{one_line(e['mechanism'], 70)}（"
                   + "、".join(sorted(same | paper) or ["題目自己指名"]) + "）" + (f"；{'放行' if ok else '不放行'}：{why}" if why else ""))
        if not ok and verdict == REPEAT:
            out += [f"  重開條件 {c['n']}：{c['text']}" for c in e.get("reopen") or []] or ["  索引沒有記重開條件，先讀原單"]
    if left[REPEAT]:
        return REPEAT, [*out, f"重複 {left[REPEAT]} 筆，不開單；改名或調參仍是同一題"]
    if left[SUSPECT]:
        return SUSPECT, [*out, f"疑似 {left[SUSPECT]} 筆，讀過原單後逐筆寫進 not_same"]
    return NEW, [*out, "可以開單" + ("" if core else "；同義詞表沒有這個機制，登記前要補")]


def judge(p, e: dict, segment: str, report: dict, count: int) -> tuple[str, dict]:
    """登記時選定的判定版本；由上往下第一個符合的。"""
    r, limits = p["research"], p["research"]["min_days"]
    days, t, excess, absolute = (report[k] for k in ("days", "excess_t", "excess_mean", "absolute_mean"))
    need = threshold(p, count)
    facts = {"days": days, "excess_t": t, "excess_mean": excess, "absolute_mean": absolute, "cumulative": count, "judge": e["judge"]}
    if days < limits["exploration" if segment == EXPLORE else "validation"] or not report["includes_delisted"]:
        return "無法判定", facts
    if segment == EXPLORE:
        ok = excess > 0 and t is not None and t >= r["base_t"] and absolute > 0
        return (PASSED_FIRST if ok else f"沒有通過（{EXPLORE}）"), {**facts, "threshold": r["base_t"]}
    score = t
    if e["judge"] == 2 and t is not None:
        first = e["segments"][EXPLORE]
        n1, n2 = first["days"], days
        score = (math.sqrt(n1) * first["excess_t"] + math.sqrt(n2) * t) / math.sqrt(n1 + n2)
    facts.update(threshold=round(need, 3), score=None if score is None else round(score, 3))
    if excess > 0 and absolute > 0 and score is not None:
        return (PASS if score >= need else "前瞻觀察"), facts
    return ("驗證段反轉" if excess < 0 else f"沒有通過（{VALIDATE}）"), facts


def candidates(p, snap) -> list[tuple[str, str]] | None:
    """清單單本文的表：第 1 欄是項次、第 2 欄是題目、最後一欄是狀態；None 是沒讀到。"""
    number = p["research"]["list_issue"]
    t = snap.thread(number) if number else None
    if t is None:
        return None
    out = []
    for text in (t.get("body") or "").splitlines():
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", text)[1:-1]]
        if len(cells) >= 3 and cells[0].isdigit() and cells[-1].startswith("候選"):
            out.append((cells[0], cells[1]))
    return out


def fingerprint(p, snap) -> str:
    h = hashlib.sha256()
    for name in [*p["research"]["inputs"], str(p.data["paths"]["research_index"])]:
        f = p.root / name
        h.update(name.encode() + b"\0" + (f.read_bytes() if f.is_file() else b"-") + b"\0")
    t = snap.thread(p["research"]["list_issue"]) if p["research"]["list_issue"] else None
    return hashlib.sha256(h.digest() + ((t or {}).get("body") or "").encode()).hexdigest()


def no_topic_valid(p, logs, snap, now: float) -> str:
    """「沒有可開的項目」的紀錄還有效到哪一天；輸入或清單變了、滿期就是 ""。"""
    f = logs / "no-topic.json"
    if not f.is_file():
        return ""
    doc = read_json(f, "沒有可開的項目")
    end = (epoch(doc.get("at")) or 0) + p["research"]["no_topic_days"] * 86400
    return iso(end) if now < end and doc.get("fingerprint") == fingerprint(p, snap) else ""


def _on(p) -> None:
    if not p["research"]["enabled"]:
        raise DevflowError("這個專案沒有啟用研究循環（research.enabled）")


def cmd_next(args) -> int:
    p = args.p()
    _on(p)
    snap = snapshot.load(p, args.now).need()
    r = slots.report(p, snap, args.now)
    if r.ready:
        print(f"先派產品單：#{r.ready[0][0]}")
        return PRODUCT_FIRST
    if r.notes or r.research_open is None:
        raise DevflowError("未查完：" + "、".join(r.notes or ["open Issue"]), SETUP)
    if r.research_open >= p["research"]["max_open"]:
        print(f"研究單已 {r.research_open} 張，上限 {p['research']['max_open']}")
        return FULL
    entries = index(p)["entries"]
    running = [e for e in entries if not finished(e)]
    if running:
        print("已登記、還沒跑完：" + "、".join(f"{e['id']}（{e['state']}）" for e in running))
        return OK
    dry = dry_rounds(entries)
    if dry >= p["research"]["stop_after_rounds"]:
        print(f"連續 {dry} 輪沒有通過：停止同一類研究，在治理單 #{p['governance_issue']} 回報並建議換方向或補資料；補資料照排，新一輪由統籌決定")
        return STOP
    rows = candidates(p, snap)
    if p["research"]["list_issue"] and rows is None:
        raise DevflowError(f"未查完：清單單 #{p['research']['list_issue']} 不在快照", SETUP)
    print(f"下一項：第 {rows[0][0]} 項 {rows[0][1]}；先跑 research check" if rows else
          "清單沒有候選：照 references/research.md 依序找，加列後再取；都沒有就留言並跑 research no-topic")
    if rows and len(rows) == 1:
        print("這是最後一項候選：派出它的同一輪就找下一批，不等結案")
    return OK


def cmd_check(args) -> int:
    p = args.p()
    code, out = compare(p, read_json(Path(args.topic), "題目"), index(p)["entries"])
    print("\n".join(out))
    return code


def cmd_register(args) -> int:
    """登記一個假設：門檻與判定版本在看資料前定下。改的是專案裡的索引，走 PR。"""
    p = args.p()
    _on(p)
    topic = read_json(Path(args.topic), "題目")
    doc = index(p)
    entries = doc["entries"]
    code, out = compare(p, topic, entries)
    print("\n".join(out))
    if code != NEW and (code == USAGE or p["strict"]):
        return code
    problems, soft = [], []
    if code != NEW:
        soft.append("和做過的題目重複或疑似（見上），核對原單與重開條件後再決定要不要留這筆登記")
    if topic.get("continues"):
        soft.append("同一假設的下一段不另登記")
    if topic["kind"] == "假設" and not str(topic.get("params") or "").strip():
        soft.append("params 要寫一組固定的參數")
    if not concepts(p, topic["mechanism"]):
        problems.append("同義詞表沒有這個機制，先補 research.synonyms，否則以後比不到")
    if args.id in {e["id"] for e in entries}:
        problems.append(f"代號 {args.id} 用過")
    rounds = ids_rounds(entries)
    mine = [e for e in rounds.get(args.round, []) if e["kind"] == "假設"]
    if rounds and args.round < max(rounds):
        soft.append(f"已經到第 {max(rounds)} 輪，不補登舊的一輪")
    if any(e["state"] != OPEN_STATE for e in mine):
        soft.append("這一輪已經開始跑，不再加登記")
    if topic["kind"] == "假設" and len(mine) >= p["research"]["max_per_round"]:
        soft.append(f"一輪最多 {p['research']['max_per_round']} 個")
    if args.round not in rounds and dry_rounds(entries) >= p["research"]["stop_after_rounds"] and not args.decision:
        soft.append("連續多輪沒有通過，開新一輪要附統籌決定 --decision <留言連結>")
    notes = by_hand(p, problems, soft)
    if problems:
        raise DevflowError("未登記：\n- " + "\n- ".join(problems))
    if args.decision:
        talk.comment_url(p, args.decision)
    e = {"id": args.id, "kind": topic["kind"], "round": args.round, "mechanism": topic["mechanism"], "data": topic["data"],
         "params": topic.get("params") or "", "state": OPEN_STATE, "issues": [args.issue] if args.issue else [],
         "papers": sorted(papers(" ; ".join(topic.get("literature") or []))), "judge": args.judge, "segments": {}, "registered_at": iso(args.now)}
    if args.decision:
        e["decision"] = args.decision
    entries.append(e)
    write_json(path(p), doc)
    remind(notes)
    count = cumulative(entries, args.round)
    print(f"已登記 {args.id}：累計 {count} 個，驗證段門檻 t ≥ {threshold(p, count):.3f}，判定第 {args.judge} 版")
    return OK


def cmd_segment(args) -> int:
    p = args.p()
    doc = index(p)
    e = next((e for e in doc["entries"] if e["id"] == args.id and e["kind"] == "假設"), None)
    if e is None:
        raise DevflowError(f"沒有登記過的假設 {args.id}")
    ran = e.setdefault("segments", {})
    if args.start:
        want = OPEN_STATE if args.segment == EXPLORE else PASSED_FIRST
        rerun = args.segment == EXPLORE and e["state"] == RUNNING and EXPLORE in ran and "verdict" not in ran[EXPLORE]
        if e["state"] != want and not rerun:
            raise DevflowError(f"{args.id} 是「{e['state']}」，不能開始{args.segment}" + ("；驗證段只跑一次" if args.segment == VALIDATE else ""))
        ran[args.segment], e["state"] = {"started_at": iso(args.now)}, RUNNING
        write_json(path(p), doc)
        print(f"{args.id} {args.segment}開始" + ("；只跑一次，中斷也不能重跑" if args.segment == VALIDATE else ""))
        return OK
    if e["state"] != RUNNING or args.segment not in ran or "verdict" in ran[args.segment]:
        raise DevflowError(f"{args.id} 的{args.segment}沒有在跑；先 --start，跑過的不重判")
    report = read_json(Path(args.report), "這一段的數字")
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)  # noqa: E731
    ok = isinstance(report, dict) and isinstance(report.get("days"), int) and isinstance(report.get("includes_delisted"), bool)
    ok = ok and number(report.get("excess_mean")) and number(report.get("absolute_mean")) and "excess_t" in report
    if not ok or not (report["excess_t"] is None or number(report["excess_t"])):
        raise DevflowError("報告要有 days、excess_mean、excess_t（算不出寫 null）、absolute_mean、includes_delisted", USAGE)
    verdict, facts = judge(p, e, args.segment, report, cumulative(doc["entries"], e["round"]))
    ran[args.segment].update(facts, verdict=verdict, finished_at=iso(args.now))
    e["state"] = verdict
    write_json(path(p), doc)
    print(f"{args.id} {args.segment}：{verdict} {json.dumps(facts, ensure_ascii=False)}")
    return OK


def cmd_conclude(args) -> int:
    """結論的文字不能比判定強：要照抄每一段的判定，沒通過時不能用有效的說法。"""
    p = args.p()
    e = next((e for e in index(p)["entries"] if e["id"] == args.id), None)
    if e is None:
        raise DevflowError(f"沒有 {args.id}")
    text = read_text(Path(args.file), "結論")
    out = [f"沒有照寫{seg}的判定「{d['verdict']}」" for seg, d in (e.get("segments") or {}).items() if d.get("verdict") and d["verdict"] not in text]
    if e["state"] != PASS:
        out += [f"第 {n} 行「{w}」比判定「{e['state']}」強" for n, l in enumerate(text.splitlines(), 1) for w in p["research"]["strong_words"] if w in l]
    why: list[str] = []
    remind(by_hand(p, why, out))
    for x in why:
        print(f"- {x}")
    print("結論和判定一致" if not out else "逐句對照結論表；比判定強的改掉再送出")
    return REFUSED if why else OK


def cmd_explore(args) -> int:
    """探索性回測：讀報酬前寫齊四項，並有統籌的決定；只列不判。"""
    from . import intake

    p = args.p()
    text = read_text(Path(args.file), "探索性回測")
    out: list[str] = []
    notes = by_hand(p, out, [f"缺「{name}」" for name in FOUR if not intake.section(text, name)])
    number = talk.comment_url(p, args.decision)
    t = snapshot.load(p, args.now).need().thread(number)
    c = next((c for c in (t or {}).get("comments", []) if c.get("url") == args.decision), None)
    if c is None:
        out.append(f"快照沒有這則決定：{args.decision}")
    elif not (talk.is_type(p, c.get("body"), "decision") and talk.marked(p, c.get("body"))):
        out.append("--decision 指的不是統籌的決定")
    for x in out:
        print(f"- {x}")
    remind(notes)
    if not out:
        print("可以跑：一個定義一次，結果只列不判，不當策略有效的證據，也不拿來挑參數")
    return REFUSED if out else OK


def cmd_no_topic(args) -> int:
    p = args.p()
    _on(p)
    with coordinator.acting(p, args) as (logs, me):
        snap = snapshot.load(p, args.now).need()
        number = talk.comment_url(p, args.url)
        if number != p["research"]["list_issue"]:
            raise DevflowError(f"要是清單單 #{p['research']['list_issue']} 的留言")
        c = next((c for c in (snap.thread(number) or {}).get("comments", []) if c.get("url") == args.url), None)
        if c is None or not talk.marked(p, c.get("body")) or not re.match(re.escape(p.text("no_topic")).replace("：", "[：:]") + r"\s*\S", first_line(c.get("body"))):
            raise DevflowError(f"快照裡那則留言要由統籌寫，第一行「{p.text('no_topic')}<理由>」")
        write_json(logs / "no-topic.json", {"url": args.url, "at": iso(args.now), "fingerprint": fingerprint(p, snap), "by": me})
    print(f"已記；研究輸入或清單有變、或滿 {p['research']['no_topic_days']} 天就恢復提醒")
    return OK


def register(sub) -> None:
    c = sub.add_parser("research", help="研究循環：下一步、比對重複、登記、判定")
    s = c.add_subparsers(dest="sub", required=True)
    s.add_parser("next", help="0 下一項、10 先派產品單、11 已滿、12 停手回報").set_defaults(run=cmd_next)
    x = s.add_parser("check", help="新題比對索引：0 新題、1 重複、3 疑似、64 判不了")
    x.add_argument("topic")
    x.set_defaults(run=cmd_check)
    x = s.add_parser("register", help="登記，定下判定版本與門檻")
    x.add_argument("topic")
    x.add_argument("--id", required=True)
    x.add_argument("--round", type=int, required=True)
    x.add_argument("--judge", type=int, choices=(1, 2), required=True, help="1 兩段各自過門檻；2 兩段合併 t")
    x.add_argument("--issue", type=int)
    x.add_argument("--decision", help="停手後開新一輪的統籌決定")
    x.set_defaults(run=cmd_register)
    x = s.add_parser("segment", help="開始或判定一段")
    x.add_argument("id")
    x.add_argument("segment", choices=(EXPLORE, VALIDATE))
    how = x.add_mutually_exclusive_group(required=True)
    how.add_argument("--start", action="store_true")
    how.add_argument("--report")
    x.set_defaults(run=cmd_segment)
    x = s.add_parser("conclude", help="結論用字和判定對照")
    x.add_argument("id")
    x.add_argument("--file", required=True)
    x.set_defaults(run=cmd_conclude)
    x = s.add_parser("explore-check", help="探索性回測開跑前的四項與核准")
    x.add_argument("--file", required=True)
    x.add_argument("--decision", required=True)
    x.set_defaults(run=cmd_explore)
    x = s.add_parser("no-topic", help="記下找過沒有可開的項目")
    x.add_argument("--url", required=True)
    x.add_argument("--session")
    x.set_defaults(run=cmd_no_topic)
