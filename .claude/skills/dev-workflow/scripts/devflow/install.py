"""把 Skill 裝到別處：整份複製，裝好的那份不依賴來源，來源可以刪。"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from . import paths
from .util import REFUSED, SETUP, DevflowError


def _is_ours(folder: Path) -> bool:
    try:
        head = (folder / "SKILL.md").read_text(encoding="utf-8")[:400]
    except (OSError, UnicodeDecodeError):
        return False
    return f"\nname: {paths.SKILL_NAME}\n" in head


def install(skills_dir: Path, replace: bool = False) -> Path:
    source = paths.skill_root()
    target = skills_dir / paths.SKILL_NAME
    if paths.overlaps(Path(os.path.realpath(target)), source):
        raise DevflowError(f"安裝位置和來源重疊：{target}", REFUSED)
    if target.is_symlink():
        raise DevflowError(f"{target} 是連結，先自行移除再安裝", REFUSED)
    if target.exists():
        if not replace:
            raise DevflowError(f"{target} 已存在；要更新加 --replace", REFUSED)
        if not _is_ours(target):
            raise DevflowError(f"{target} 不是 {paths.SKILL_NAME}，不覆蓋", REFUSED)
    try:
        skills_dir.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=f".{paths.SKILL_NAME}-", dir=skills_dir))
    except OSError as e:
        raise DevflowError(f"安裝位置寫不進去：{skills_dir}（{e}）", SETUP) from None
    old = stage / "old"
    try:
        shutil.copytree(source, stage / "new", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
        if target.exists():
            os.replace(target, old)
        try:
            os.replace(stage / "new", target)
        except OSError:
            if old.exists():
                os.replace(old, target)
            raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return target
