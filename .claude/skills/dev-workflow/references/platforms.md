# 附錄：平台與代理的差異

| 項目 | 差異 |
| --- | --- |
| Windows | 用 `python` 或 `py -3` 代替 `python3`；`D events run` 只有各呼叫的時限，沒有整輪的總時限；沒有時區資料時 `timezone` 寫 `+08:00`。偵測不到前任程序是否還在，busy 標記一律當成還在跑，要自己確認後刪掉 |
| PowerShell | hook 以 shell 的寫法讀命令，PowerShell 特有的語法可能判成讀不懂而擋下 |
| Claude Code | hook 放 `settings.json`，退役的 session 每個工具都擋 |
| Codex | hook 只看得到 shell 命令、`apply_patch` 與 MCP 工具；沒有回合失敗與確認框事件，要靠讀畫面。用 `write_stdin` 送進已開啟程序（例如 `sh`、`python3`）的內容沒有事件，擋不到。hook 要使用者先核可，沒核可或設定改過時可能沒有任何提示，worktree 共用主 checkout 的設定與核可，見 [hook 核可](setup.md#codex-的-hook-核可)；預設沙箱寫不進 `.git` 與家目錄，也沒有網路，`codex exec` 又可能自動放行沙箱外的命令，見[安裝與設定](setup.md#codex-的沙箱) |
| Orca | `dispatch.backend` 是 `orca`：工具在本機呼叫 `orca worktree create`／`rm` 與 `terminal list`，`D events run` 讀統籌的畫面或狀態並送一行短訊；其餘 `orca` 命令只印出來 |
| 沒有 Orca | `dispatch.backend` 設 `git`：worktree 建在 `paths.worktree_dir`（預設在管理 checkout 旁），自己開 terminal。換手、喚醒、`notify`、`dispatch-send`、`review-launch` 改印在哪裡啟動、貼上什麼；畫面由貼的人看，`--screen-file` 可省；`D events run` 只印要通知的內容，不記成已喚醒，貼上之後跑 `D events woke` |
| 只有一個 session | 流程不變：同一個人先後當統籌與工程師，審查另開全新的 session |
| macOS | 部分目錄是連結（例如暫存目錄）；結案會拒絕經過連結的 `--extra-dir`，給實際路徑 |

## 定時跑一輪

`D events run` 跑完一輪就結束：抓 GitHub 快照、記事件；要叫醒統籌時讀它的 terminal 畫面或 [Orca Chat 的狀態](#統籌在-orca-chat)，能送才送一行 `text.wake_notice`，再記結果。手動跑一次就是一輪；自動排程只是定時跑同一個命令。這個工具不會自己啟動、安裝或啟用排程。要使用者不在時也會叫醒統籌，由使用者照這一節自己設；**設了之後會定時連 GitHub**，用 `gh` 既有的登入跑 `D snapshot commands` 列的唯讀查詢，每 2 分鐘一輪約是一小時 30 次、每次 4 個以上的查詢。

### 設定前

1. 在專案的管理 checkout 手動跑一次 `D events run`，結果符合預期才設排程。
2. 排程的 `PATH` 通常只有系統目錄，找不到 `gh`、`orca`。用 `command -v python3 git gh orca` 查各自的目錄，寫進範例的 `PATH`；或在 `.devflow/workflow.local.json` 的 `tools` 寫它們的完整路徑。
3. 把範例的 `{{…}}` 換成這台機器的值：`{{PROJECT}}` 是管理 checkout、`{{SKILL}}` 是這個 Skill 的目錄、`{{LOG}}` 是日誌檔、`{{PATH}}` 是上一步的目錄以 `:` 相連、`{{PYTHON}}` 是 `python3`，都用完整路徑；`{{NAME}}` 是自訂的英數名稱，一個專案一個，檔名、Label 與停用命令都用它。資料目錄另外用 `DEVFLOW_DATA_DIR` 指定時，也要寫進排程的環境變數。

一個專案只設一個排程。同時跑到兩輪時，後到的印「另一輪還在跑」就結束。

### macOS：launchd

存成 `~/Library/LaunchAgents/devflow.{{NAME}}.plist`，先用 `plutil -lint <檔>` 檢查。值裡的 `&`、`<`、`>` 要寫成 `&amp;`、`&lt;`、`&gt;`：

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>devflow.{{NAME}}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{{PYTHON}}</string>
    <string>{{SKILL}}/scripts/devflow.py</string>
    <string>--project</string><string>{{PROJECT}}</string>
    <string>events</string><string>run</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>{{PATH}}</string></dict>
  <key>StartInterval</key><integer>120</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>{{LOG}}</string>
  <key>StandardErrorPath</key><string>{{LOG}}</string>
</dict>
</plist>
```

`ProcessType` 要設 `Interactive`：`Background` 會限制 CPU 與磁碟，主機忙的時候一輪可能拖很久。

### Linux：systemd timer

存成 `~/.config/systemd/user/devflow-{{NAME}}.service` 與同名的 `.timer`，用 `systemd-analyze --user verify <檔>` 檢查。值裡的 `%` 要寫成 `%%`：

```ini
[Service]
Type=oneshot
Environment="PATH={{PATH}}"
ExecStart="{{PYTHON}}" "{{SKILL}}/scripts/devflow.py" --project "{{PROJECT}}" events run
TimeoutStartSec=240
```

```ini
[Timer]
OnActiveSec=1min
OnUnitInactiveSec=2min

[Install]
WantedBy=timers.target
```

使用者登出後 user timer 會停。登出後也要跑時，由使用者決定要不要執行 `loginctl enable-linger`：它讓這個使用者的所有 user 服務在登出後繼續跑。

### Linux：cron

沒有 systemd 時用。`crontab -e` 加一行；路徑裡的 `%` 要寫成 `\%`：

```text
*/2 * * * * PATH="{{PATH}}" "{{PYTHON}}" "{{SKILL}}/scripts/devflow.py" --project "{{PROJECT}}" events run >> "{{LOG}}" 2>&1
```

### 啟用、確認、停用

| | 啟用 | 有沒有在跑 | 停用 |
| --- | --- | --- | --- |
| launchd | `launchctl bootstrap gui/$(id -u) <plist>` | `launchctl print gui/$(id -u)/devflow.{{NAME}}` 的 `runs` 與 `last exit code` | `launchctl bootout gui/$(id -u)/devflow.{{NAME}}`，再刪 plist；只停不刪，下次登入會再啟動 |
| systemd | `systemctl --user daemon-reload`，再 `systemctl --user enable --now devflow-{{NAME}}.timer` | `systemctl --user list-timers`；輸出看 `journalctl --user -u devflow-{{NAME}}` | `systemctl --user disable --now devflow-{{NAME}}.timer` |
| cron | 存檔就啟用 | `crontab -l`，與日誌最後一輪的時間 | `crontab -e` 刪掉那一行 |

日誌每一輪以 `[<UTC 時間>] 開始一輪` 開頭，沒有新的一輪就是沒在跑。日誌檔不會自己變小，太大時由使用者清。

### 統籌在 Orca Chat

統籌登記的識別碼決定走哪一種介面：`orca_session_id:<id>` 是 Chat，用 `orca agent show`／`send`／`wait`；其他都當 terminal handle。Orca 要有這三個命令（1.4.323 實測）。

- **設定**：在那個 Chat 裡跑 `D coordinator start --terminal "orca_session_id:$ORCA_AGENT_SESSION_ID"`；已經是統籌就用 `D coordinator beat --terminal …` 改。不要填 Chat 裡的 `ORCA_TERMINAL_HANDLE`，terminal 的命令對它沒有用。
- **驗證**：`orca agent show <識別碼> --json` 的 `kind` 是 `chat`、`places` 不是空的。Chat 閒置、佇列有還沒通知的事件時，從另一個 terminal 跑一次 `D events run`，要印「已送出」，Chat 開始新回合。印的說明是送出後約 10 秒內看到的，要看後來的結果：`logs/events.jsonl` 最後一列 `wake` 的 `request` 拿去跑 `orca agent wait <request>`。
- **停用**：不跑 `D events run` 就不會送。有排程就照[停用](#啟用確認停用)；統籌改回 terminal 時跑 `D coordinator beat --terminal <terminal handle>`。

| Chat 的狀態 | 這一輪 |
| --- | --- |
| 主對話閒置；背景工作還在跑也算 | 送出，開始新回合 |
| 主對話正在回合中 | 不送、不記失敗，exit 3；下一輪再看。排進佇列的短訊收不回來，那個回合裡統籌可能已處理完事件或換手 |
| 等核可、等使用者回答 | 不送，記成失敗；由使用者到 Chat 處理 |
| 沒有狀態（分頁關了，或還沒有過回合）、狀態或欄位不認得、識別碼是 terminal 代理、這台 Orca 沒有這個 Chat、舊版 Orca 沒有 `agent` 命令、Orca 沒開 | 不送，記成失敗並寫原因 |

- 已送出：Orca 回 `accepted`，而且查到回合已開始或已結束（Orca 查不了回合時只看 `accepted`）。它不表示事件處理完；事件標 `done` 才離開佇列。回合開始後以失敗結束也算已送出，不會再為同一批叫，過了 `monitor.stale_minutes` 日誌會印「待使用者：請開統籌」，但只在統籌的心跳比最早的未處理事件舊時才印。
- 沒有送出：Orca 明說沒送，或 Chat 在開始回合之前退回。照 `monitor.wake_retry_minutes` 重試，急件每一輪都再看。
- 結果不明：送出逾時、回覆看不懂、收下但回合還沒開始、現在讀不到回合、Orca 找不到處理它的回合。有 `requestId` 時一收到就記在 `request`，下次要送之前先用 `orca agent wait` 查那一次：已開始回合就補記、不重送；還在等或現在讀不到就不重送同一批，下一輪再查，過了 `monitor.wake_retry_minutes` 每一輪印「待使用者」，之後的新事件照常叫；退回或找不到回合才再送。送出逾時沒有 `requestId`，查不了，過了 `monitor.wake_retry_minutes` 會再送，可能重複。
- 限制：短訊在 Chat 裡和使用者打的字長得一樣。讀不到輸入框裡沒送出的字，Chat 的訊息也不經過輸入框。讀完狀態到送出之間約 1 秒，剛好開始的回合會讓短訊排在它之後。只送本機 Orca 的 Chat，不送配對主機上的。Chat 執行 `/clear` 後識別碼不變；`D coordinator status` 印的 session 和 `D whoami` 對不上時，要重新接手。

### 結果

| exit | 意思 |
| ---: | --- |
| 0 | 做完：不用喚醒、已送出、另一輪還在跑，或沒有 Orca 而只印內容 |
| 2 | 設定或檔案有問題，事件可能沒有記下來 |
| 3 | 這一輪有一段沒做到：GitHub 讀不到、沒有叫醒統籌，或超過總時限 |

- GitHub 讀不到時印原因，只處理本機的承諾與 session 事件；舊快照不變，也不拿來判定。
- 不送字、記成失敗：畫面有確認框、讀不到畫面或逾時、terminal 不在、Orca 拒收（例如正由手機操作）、讀畫面時統籌剛開始換手或換了 terminal、輸入框有還沒送出的文字（Orca 的 `draft`；舊版 Orca 沒有這個欄位，看不出來）。介面自己顯示的灰色建議字通常不算在 `draft` 裡，算進去時一樣不送。
- 確認框字樣比對整個畫面：畫面上只是文字提到「Esc to cancel」這類字樣時也會擋，讓它捲出畫面就好。
- 不送字、不記失敗：沒有統籌心跳、統籌正在換手、Chat 正在回合中、上一次送進 Chat 的短訊還沒有結論而且沒有新事件。
- 統籌的心跳過期時照送，送到它最後登記的 terminal 或 Chat：閒置等事件的統籌本來就不會更新心跳。
- 連續沒送成時日誌會印「待使用者：從…起連續 N 次沒有送成或結果不明」，只算現在還沒通知的那批。到那個 terminal 選好確認框，或送出、清掉輸入框的文字；急件下一輪就會送，其他的等 `monitor.wake_retry_minutes`。
- 送出後不知道結果（逾時、被中斷、結果寫不進去、Orca 沒說清楚有沒有寫進去、收下之後停在權限確認框或程序換過了）：`monitor.wake_retry_minutes` 內不重送同一批，之後還沒處理才再送一次，所以統籌可能收到重複的短訊。
- terminal 裡的統籌正在做事時照送，短訊排在它的輸入佇列，不會打斷。
- 手動送時由送的人看 `orca terminal send` 印的結果：`result.send.accepted` 是 `true`、沒有「delivery was not observed」的警告，才跑 `D events woke`；不是就跑 `D events woke --failed <原因>`。`orca agent send` 看 `result.status` 是 `accepted`。
- 剩下的風險：讀完畫面到 Orca 按下 Enter 之間約 1 秒。這段時間使用者剛好打的字會和短訊一起送出；剛跳出的確認框由 Orca 拒收，Orca 認不出的選單擋不到。terminal 裡的代理已經結束、只剩 shell 時，短訊會被當成一行不存在的命令，但記成已送出；過了 `monitor.stale_minutes` 日誌會印「待使用者：請開統籌」。
- 被強制結束的一輪不會擋住下一輪。它留下的資料鎖最多 60 秒後自動收回。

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
