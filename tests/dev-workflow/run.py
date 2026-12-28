#!/usr/bin/env python3
"""把測試分成小批同時跑；項目與 `python -m unittest discover -s tests/dev-workflow` 相同。參數是名稱的一部分，用來挑選。"""

import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
BATCH = 3


def names():
    def walk(suite):
        for item in suite:
            if isinstance(item, unittest.TestSuite):
                yield from walk(item)
            else:
                yield item
    found = []
    for test in walk(unittest.defaultTestLoader.discover(str(HERE))):
        if type(test).__name__ == "_FailedTest":
            sys.exit(f"載入失敗：{test}")
        found.append(test.id())
    return found


def main():
    known = names()
    if lost := [a for a in sys.argv[1:] if not any(a in n for n in known)]:
        sys.exit(f"沒有執行任何測試：沒有名稱含「{'」「'.join(lost)}」的測試")
    picked = [n for n in known if not sys.argv[1:] or any(a in n for a in sys.argv[1:])]
    if not picked:
        sys.exit("沒有執行任何測試：找不到測試")
    started = time.monotonic()

    def one(batch):
        return batch, subprocess.run([sys.executable, "-m", "unittest", "-v", *batch], cwd=HERE, env=env, capture_output=True,
                                     text=True, encoding="utf-8")

    failed, skipped = 0, 0
    batches = [picked[i:i + BATCH] for i in range(0, len(picked), BATCH)]
    with tempfile.TemporaryDirectory() as cache, ThreadPoolExecutor(max(2, min(6, (os.cpu_count() or 2) // 2))) as pool:
        env = {**os.environ, "PYTHONPYCACHEPREFIX": cache}
        for batch, done in pool.map(one, batches):
            ran = re.search(r"^Ran (\d+) test", done.stderr, re.M)
            for reason in re.findall(r"\.\.\. skipped (.+)", done.stderr):
                skipped += 1
                print(f"跳過（{' '.join(batch)} 其中一項）：{reason}")
            if done.returncode or not ran or int(ran[1]) != len(batch):
                failed += 1
                print(f"FAIL {' '.join(batch)}\n{done.stderr}")
    print(f"Python {sys.version.split()[0]}：{len(picked)} 項，{failed} 批失敗，跳過 {skipped} 項，{time.monotonic() - started:.1f} 秒")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
