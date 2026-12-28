# 附錄：平台與代理的差異

| 項目 | 差異 |
| --- | --- |
| Windows | 用 `python` 或 `py -3` 代替 `python3`；沒有時區資料時 `timezone` 寫 `+08:00`。偵測不到前任程序是否還在，busy 標記一律當成還在跑，要自己確認後刪掉 |
| PowerShell | hook 以 shell 的寫法讀命令，PowerShell 特有的語法可能判成讀不懂而擋下 |
| Claude Code | hook 放 `settings.json`，退役的 session 每個工具都擋 |
| Codex | hook 只看得到 shell 命令、`apply_patch` 與 MCP 工具；沒有回合失敗與確認框事件，要靠讀畫面。用 `write_stdin` 送進已開啟程序（例如 `sh`、`python3`）的內容沒有事件，擋不到。hook 要使用者先核可，沒核可或設定改過時可能沒有任何提示，worktree 共用主 checkout 的設定與核可，見 [hook 核可](setup.md#codex-的-hook-核可)；預設沙箱寫不進 `.git` 與家目錄，也沒有網路，`codex exec` 又可能自動放行沙箱外的命令，見[安裝與設定](setup.md#codex-的沙箱) |
| Orca | `dispatch.backend` 是 `orca`：工具在本機呼叫 `orca worktree create`／`rm` 與 `terminal list`；其餘 `orca` 命令只印出來 |
| 沒有 Orca | `dispatch.backend` 設 `git`：worktree 建在 `paths.worktree_dir`（預設在管理 checkout 旁），自己開 terminal。換手、喚醒、`notify`、`dispatch-send`、`review-launch` 改印在哪裡啟動、貼上什麼；畫面由貼的人看，`--screen-file` 可省 |
| 只有一個 session | 流程不變：同一個人先後當統籌與工程師，審查另開全新的 session |
| macOS | 部分目錄是連結（例如暫存目錄）；結案會拒絕經過連結的 `--extra-dir`，給實際路徑 |
