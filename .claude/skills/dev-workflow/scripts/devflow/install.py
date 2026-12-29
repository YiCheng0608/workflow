"""把 Skill 裝到別處：整份複製，裝好的那份不依賴來源，來源可以刪。

已裝好同一版就不動；不同版本要 --replace，換掉之前先備份。只動 dev-workflow 這一個目錄或連結，
舊安裝器留下的其他連結只列出來，由使用者自己刪。"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from . import __version__, paths
from .util import REFUSED, SETUP, DevflowError

SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
# 1.0.0 以前這個 repo 的安裝器會一併連結的 Skill，現在已移除
OLD_SKILLS = ("auto-commit", "intake", "orchestrator", "runtime-preflight", "task-flow", "worktree-setup", "worktree-teardown")


def _is_ours(folder: Path) -> bool:
    try:
        head = (folder / "SKILL.md").read_text(encoding="utf-8")[:400]
    except (OSError, UnicodeDecodeError):
        return False
    return f"\nname: {paths.SKILL_NAME}\n" in head


def _version(folder: Path) -> str:
    try:
        text = (folder / "scripts" / "devflow" / "__init__.py").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return "版本不明"
    found = re.search(r'^__version__ = "([^"]+)"', text, re.M)
    return found[1] if found else "版本不明"


def _contents(folder: Path) -> dict[str, bytes]:
    out = {}
    for here, folders, files in os.walk(folder):
        skip = SKIP(here, folders + files)
        folders[:] = [x for x in folders if x not in skip]
        for name in files:
            if name not in skip:
                file = Path(here) / name
                out[file.relative_to(folder).as_posix()] = os.readlink(file).encode() if file.is_symlink() else file.read_bytes()
    return out


def differences(a: Path, b: Path) -> list[str]:
    old, new = _contents(a), _contents(b)
    return sorted(k for k in {*old, *new} if old.get(k) != new.get(k))


def backup(what: Path) -> Path:
    """複製一份到代理不會掃描的地方；不自動清。"""
    root = paths.backup_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("%Y%m%d-%H%M%S-"), dir=root))
        if what.is_dir():
            shutil.copytree(what, folder / what.name, symlinks=True, ignore=SKIP)
        else:
            shutil.copy2(what, folder / what.name)
    except OSError as e:
        raise DevflowError(f"備份寫不進去，沒有改動：{root}（{e}）", SETUP) from None
    return folder / what.name


def _link(place: Path) -> tuple[str, Path]:
    """(連結的原文, 指到的位置)；不要求那裡還在。"""
    raw = os.readlink(place)
    return raw, Path(os.path.normpath(place.parent / raw))


def _repo_link(place: Path) -> bool:
    """連結的寫法像這個 repo 的舊安裝器建的：…/.claude/skills/<同名>。"""
    return place.is_symlink() and _link(place)[1].parts[-3:] == (".claude", "skills", place.name)


def install(skills_dir: Path, replace: bool = False) -> tuple[Path, list[str]]:
    """回傳 (裝好的位置, 給使用者看的說明)。"""
    source = paths.skill_root()
    target = skills_dir / paths.SKILL_NAME
    if paths.overlaps(Path(os.path.realpath(skills_dir)) / paths.SKILL_NAME, source):
        raise DevflowError(f"安裝位置和來源重疊：{target}。要裝到別的專案就在那個專案裡執行，或加 --project <專案>", REFUSED)
    undo, notes = f"rm -r {shlex.quote(str(target))}", []
    if target.is_symlink():
        raw, points = _link(target)
        if not (_is_ours(target) or not target.exists() and _repo_link(target)):
            raise DevflowError(f"{target} 是連結，指到 {raw}，不是 {paths.SKILL_NAME}，不動它", REFUSED)
        if not replace:
            raise DevflowError(f"{target} 是舊安裝方式的連結，指到 {raw}；加 --replace 換成獨立的複本（只換掉連結，不動它指到的目錄）", REFUSED)
        notes.append(f"已把連結換成獨立的複本；原本指到 {points}，那裡沒有動")
        notes.append(f"要還原：{undo} && ln -s {shlex.quote(raw)} {shlex.quote(str(target))}")
    elif target.exists():
        if not _is_ours(target):
            raise DevflowError(f"{target} 不是 {paths.SKILL_NAME}，不覆蓋", REFUSED)
        changed = differences(target, source)
        if not changed:
            return target, [f"已經是這一版（{__version__}），沒有改動"]
        if not replace:
            raise DevflowError(f"{target} 已存在（{_version(target)}），和這一版（{__version__}）有 {len(changed)} 個檔不同："
                               f"{'、'.join(changed[:5])}{'…' if len(changed) > 5 else ''}。要更新加 --replace，會先備份", REFUSED)
        kept = backup(target)
        notes.append(f"{_version(target)} → {__version__}；原本的備份在 {kept}")
        notes.append(f"要還原：{undo} && cp -R {shlex.quote(str(kept))} {shlex.quote(str(target))}")
    try:
        skills_dir.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=f".{paths.SKILL_NAME}-", dir=skills_dir))
    except OSError as e:
        raise DevflowError(f"安裝位置寫不進去：{skills_dir}（{e}）", SETUP) from None
    old = stage / "old"
    try:
        shutil.copytree(source, stage / "new", ignore=SKIP)
        if target.is_symlink() or target.exists():
            os.replace(target, old)
        try:
            os.replace(stage / "new", target)
        except OSError:
            if old.is_symlink() or old.exists():
                os.replace(old, target)
            raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return target, notes


def old_links(folders: list[Path]) -> list[str]:
    """舊安裝器留下、這一版已移除的 Skill 連結；只列出來。"""
    out, seen = [], set()
    for folder in folders:
        if (real := os.path.realpath(folder)) in seen:
            continue
        seen.add(real)
        for name in OLD_SKILLS:
            place = folder / name
            if not _repo_link(place):
                continue
            raw, points = _link(place)
            siblings = points.parent
            ours = any(_is_ours(siblings / paths.SKILL_NAME) or (siblings / x / "SKILL.md").is_file() for x in OLD_SKILLS if x != name)
            state = "還能用" if place.exists() else "已失效"
            sure = "" if ours else "；來源看不出是這個 repo，自己確認過再刪"
            out.append(f"{state}：{place} → {raw}{sure}\n    刪除連結：rm {shlex.quote(str(place))}")
    return out


def places(project: Path | None) -> dict[str, Path]:
    out = {**paths.install_targets(project), "codex-user（舊位置）": paths.codex_home() / "skills"}
    if os.environ.get("CLAUDE_CONFIG_DIR"):  # 舊安裝器不看這個變數
        out["claude-user（預設位置）"] = paths.home() / ".claude" / "skills"
    return out


def check(project: Path | None) -> list[str]:
    """每個安裝位置的狀態與舊連結；只讀。"""
    source, out, seen = paths.skill_root(), [f"這一版：{__version__}"], {}
    found = places(project)
    for name, folder in found.items():
        target = folder / paths.SKILL_NAME
        real = os.path.realpath(folder)
        if real in seen:
            out.append(f"{name}：和 {seen[real]} 是同一個目錄")
            continue
        seen[real] = name
        if target.is_symlink():
            state = f"{'連結' if target.exists() else '失效的連結'} → {os.readlink(target)}"
        elif not target.exists():
            state = "沒有安裝"
        elif not _is_ours(target):
            state = f"有同名的其他東西，安裝時不會覆蓋：{target}"
        else:
            changed = differences(target, source)
            state = f"{_version(target)}，{f'有 {len(changed)} 個檔和這一版不同' if changed else '和這一版相同'}：{target}"
        out.append(f"{name}：{state}")
    links = old_links(list(found.values()))
    out.append(f"舊 Skill 的連結 {len(links)} 個（這個工具不會刪）" if links else "沒有舊 Skill 的連結")
    return out + links
