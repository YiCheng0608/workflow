"""需求到發布的開發流程工具（標準庫；只有 snapshot fetch 與 events run 會連網）。"""

__version__ = "1.1.0"


def FLOW():
    """掛上子命令的流程模組，依流程先後。"""
    from . import (access, authorize, close, commitments, coordinator, dispatch, events, guard, intake, lesson, patrol, release,
                   research, review, setup, snapshot, talk)

    return (snapshot, coordinator, patrol, events, commitments, talk, intake, dispatch, review, close, lesson, release,
            research, authorize, guard, setup, access)
