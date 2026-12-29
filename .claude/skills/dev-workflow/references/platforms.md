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

## 換手條件的兩個數字

`D patrol` 與 `D coordinator beat` 自己讀，只算主對話；`--compactions`、`--context` 有給就用給的。讀不到時印「讀不到」與原因，不當成 0，也不影響其他判定，要自己看畫面後用參數給。

| 代理 | 壓縮次數 | context |
| --- | --- | --- |
| Claude Code（2.1.358 實測） | 對話紀錄 `projects/*/<session>.jsonl` 的 `compact_boundary`，與 `PostCompact` hook 記的次數，取大的。子代理壓縮時 hook 的 `session_id`、`transcript_path` 都是父 session 的，只多 `agent_id`、`agent_type`；有 `agent_id` 的不算。專案與個人都接了 hook 時同一次會記兩列，以摘要的雜湊認出是同一次；沒有摘要的列最多合起來算 1 次 | 對話紀錄最後一次呼叫的 `input_tokens`＋`cache_read_input_tokens`＋`cache_creation_input_tokens` |
| Codex（0.180.0 `codex exec` 實測） | `sessions/*/*/*/rollout-*-<session>.jsonl` 的 `compacted` 列；子代理有自己的 rollout，不會混進來。不用 hook，`hooks.json` 不必為此重新核可 | 同一份 rollout 最後一列不是 0 的 `last_token_usage.input_tokens`（已含快取） |
| 其他代理 | 讀不到，手動給 | 讀不到，手動給 |

- 找紀錄用的是 `D whoami` 印的 session。`DEVFLOW_SESSION` 或 `--session` 設成別的名稱時找不到，要手動給。
- 位置跟著 `CLAUDE_CONFIG_DIR`、`CODEX_HOME`；紀錄關掉或搬走時讀不到。
- 從壓縮過的 session 分叉出來的新 session（Claude Code 的 `--fork-session`）會帶著原本的壓縮次數。
- 剛壓縮完、還沒有新的呼叫時，context 讀不到，下一輪就有。
- 已接上 hook 的專案要重跑 `D hook-config --provider claude --scope <project 或 user> --write` 才有 `PostCompact`；沒有它時只靠對話紀錄。
