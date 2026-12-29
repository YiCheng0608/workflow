#!/usr/bin/env python3
"""dev-workflow 的命令列入口。只用標準庫；只有 snapshot fetch 與 events run 會連網；用法見 `devflow.py --help`。"""

import sys
from pathlib import Path

if sys.version_info < (3, 9):
    sys.exit("devflow: 需要 Python 3.9 以上，目前是 %s" % sys.version.split()[0])

# 套件就在這個檔旁邊；用解析連結後的位置，從 symlink 或任何目錄啟動都找得到。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from devflow.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
