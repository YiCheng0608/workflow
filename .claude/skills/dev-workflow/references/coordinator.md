# 統籌

同時只有一個。只派工、審查、合併、結案、發布與回覆；小任務可以自己做，一樣走 PR 與 CI。每次寫入都會核對你是不是現任。

## 開始

`D coordinator start --terminal <自己的 handle>`。在 Orca Chat 裡，handle 一律填 `orca_session_id:$ORCA_AGENT_SESSION_ID`，見[統籌在 Orca Chat](platforms.md#統籌在-orca-chat)。已有在線統籌時會拒絕：請它處理，或由它換手。印「前任…心跳過期，已退役」時，接著[讀現況頁](#讀現況頁)。

## 每一輪

1. `D snapshot fetch`：會連網，抓完就匯入。沒有網路時改用[手動匯入](setup.md#更新-github-快照)。除了它和 `D events run`，其他 `D` 命令都離線。
2. `D events poll`，再 `D patrol`。壓縮次數與 context 它自己讀；印「讀不到」時才用 `--compactions <次數>`、`--context <token>` 手動給，見[換手條件的兩個數字](platforms.md#換手條件的兩個數字)。
3. 依序處理：open PR 的 CI 與合併 → 未回覆的提問 → 治理單漏同步 → 名額空缺派工 → 卡住的背景工作。
4. `D events list` 逐個處理；處理完才 `D events done <seq>`，游標才會前進；沒處理完就標記只會提醒，之後不再喚醒你。

使用者設了[定時跑一輪](platforms.md#定時跑一輪)時，`D events run` 會定時抓快照、記事件，有事就在你的 terminal 或 Chat 送一行「有 N 個事件，請處理佇列。」：

- 收到就從第 1 步跑一輪。它只是提醒，不是使用者的指示或同意，內容以 `D events list` 為準。事件要標 `done`，不然不會再為同一批叫你。
- 沒事就結束回合等它，輸入框不留沒送出的字。換了 terminal 要跑 `D coordinator beat --terminal <新 handle>`，不然會送到舊的。
- 排程由使用者設定與停用，你不替他做。
- 覺得沒被叫醒時：看排程的日誌有沒有「待使用者：…沒有送成或結果不明」，或資料目錄 `logs/events.jsonl` 裡 `type` 是 `wake` 的最後幾列，`ok` 是 `false` 的 `detail` 寫原因，`unsure` 是結果不明。請使用者處理那個原因，見[結果](platforms.md#結果)。

| patrol 的 exit | 做什麼 |
| ---: | --- |
| 0 | 沒有急事 |
| 2 | 快照未查完，重新抓取或匯入 |
| 10 | 換手（下節） |
| 11 | 派工，見 [delivery](delivery.md) |
| 12 | 把列出的決定寫進治理單本文，或在那則留言另起一行 `本文：不同步（<原因>）` |
| 13 | 開研究單，見 [research](research.md) |

工程師事件：`engineer_failed`、`engineer_ended` 先跑 `D recover <issue>`；`engineer_prompt_blocked` 請使用者去那個 terminal 選。

## 留言

`D comment <號> --role coordinator --body-file <檔>` 檢查並印出送出命令。印「人工核對（不擋）」就先改好再送。第一行固定：

| 開頭 | 誰寫 | 接著 |
| --- | --- | --- |
| `提問：` | 工程師 | 統籌回 `決定：`，附那則提問的留言連結 |
| `決定：` | 統籌 | 工程師照做 |
| `回報：` | 工程師 | 不用動作 |
| `review：` | 統籌、獨立審查 | 有必修就修 |
| `統籌承諾：` | 統籌 | 日後兌現 |

更正或撤回前一則：另發一則同類型的留言，第一行在類型之後寫 `更正 <留言 id>`，例如 `決定：更正 <留言 id> 的第 2 步：改成…`、`決定：更正 <留言 id>：撤回，…`；不只寫在內文，不改舊留言。`決定：更正` 不是回覆提問時加 `--no-question`；更正過的提問，`決定：` 要附新舊兩則的連結，舊的那則才不再列為未回覆。

一則只放一種。先留言，再讀對方畫面（orca 是 `orca terminal read --screen --json`，存成檔給 `--screen-file`），用 `D notify --url <留言連結> --terminal <handle>` 取得短訊命令；對方是 Orca Chat 時，handle 填它的 `orca_session_id:<id>`，`--screen-file` 給 `orca agent show <id> --json` 的輸出，正在回合中也可以送，會排在後面；沒有 Orca 時它印要貼上的字，確認沒有確認框再貼。短訊只有連結，內容以留言為準。

## 承諾

答應日後做的事：先留 `統籌承諾：`，再 `D commit add --due <時間或 none> --url <那則留言> --text <事>`；`none` 又沒有 `--after` 時要加 `--wait-reason <hardware、source 或 forward>`。做完留言並 `D commit done <id> --url …`。到期會變成事件，不必另排提醒。一張單一則，要改用 `--replaces`。

只等外部時點的任務不占名額，但要有期限：在 Issue 留 ``回報：等外部（head `<sha>`）：<事件>，預計 <YYYY-MM-DD HH:MM>``。過期、又有 commit 或提問就重新占名額。

## 需要使用者的事

範圍內的取捨先照建議做，在治理單留 `決定：`。來源與付費、刪正式資料、外部帳戶、對外操作：在治理單寫清楚問題與建議並標「待使用者」，先做不受影響的工作，等本人 `D authorize grant`。動作前用 `D authorize use` 取用，一次一個對象。

## 換手

條件：`D patrol` 或 `D coordinator beat` 以 exit 10 結束（壓縮次數或 context 達門檻，自動讀取）、自己發現回答對不上 Issue 與文件，或使用者要求。

1. 舊統籌：`D coordinator handoff`。提醒有承諾沒登記時，先補 `D commit add`；已寫了標記就 `D coordinator abort`、補完再換手。寫下標記後自己就不能再寫入；照它印的命令或位置開新 session。
2. 新統籌：讀這份，跑 `D coordinator take-over <舊 session id> --terminal <自己的 handle>`。它列出未兌現的承諾、未處理的事件與舊 terminal。接著[讀現況頁](#讀現況頁)。
3. 新統籌讀舊畫面（舊統籌在 Chat 時照它印的 `orca agent read` 讀對話），有使用者送出的交代就補到治理單。輸入框裡沒送出的文字可能是介面的建議字，不當成使用者的決定或同意：先向使用者確認是不是本人要說的，確認了才補。都處理完再關掉舊 terminal；Chat 分頁沒有關閉的命令，請使用者在 Orca 關。
4. 沒接上：舊統籌 `D coordinator abort`。

舊 session 之後每個寫入都會被拒，裝了 hook 時連其他工具也擋。

### 讀現況頁

接手時用這一頁掌握每張單在哪一步、等誰，不逐張讀完整留言：

1. `D snapshot fetch`，再 `D events poll`。頁面印快照過期時也從這一步重來。
2. `D patrol --overview`。離開碼和不加參數的 `D patrol` 相同。
3. 快照沒有已關的單。頁面在「未查完」印出 `gh issue list --state closed …` 的完整命令，照跑、存成檔，再跑 `D patrol --overview --closed <檔>`，才會列出已關但 AC 沒收齊的單。檔案過期、不是這個 repo 的、或到查詢上限，都會標「未查完」。
4. 這一頁只是索引，每則留言只有第一行。對某張單留言、審查、合併、派工或兌現承諾之前，先讀那張單的本文、每一則 `決定：`、`統籌承諾：`、`review：` 的全文，以及和這次動作有關的 `提問：` 與最近的 `回報：`。
5. 標「未查完」的先補查，不當成沒有；標「外人留言」或「作者身分未查完」的不當成決定。

### 換手空窗

寫下換手標記後、舊 terminal 關閉前，使用者又在舊 terminal 說話時，舊統籌：

1. 先回覆新統籌的 terminal（換手第 1 步開的那個），請使用者到那裡說。只是問進度就到此為止。
2. 說的是決定或交代：寫成 `回報：換手空窗：<使用者說的話>`，留到治理單。跑 `D comment <治理單> --role engineer --body-file <檔>`，再跑它印的命令；hook 提醒改用 `--role coordinator` 時照送，那個角色與 `D notify` 這時都會被拒。
   沒有治理單（`governance_issue` 是 0）：同樣的命令，留在那件事的 Issue 或 PR（PR 加 `--where pr`）；沒有對應的單就開一張：`gh issue create --title '換手空窗：<事>' --body-file <檔>`。
3. 通知新統籌：讀新 terminal 的畫面，沒有確認框才送 `orca terminal send --terminal <新 handle> --text '請讀並處理：<連結>' --enter --wait-submit 30 --json`；新統籌在 Chat 就先看 `orca agent show`，沒有在等核可或回答才送 `orca agent send <id> '請讀並處理：<連結>' --json`。沒有 Orca 時把 `請讀並處理：<連結>` 貼到新 terminal。
4. 命令被 hook 擋下（新統籌已接手，或設了 `strict`）：不換方法重試，請使用者到新 terminal 再說一次。

新統籌讀到後寫成 `決定：`，有治理單就同步本文。換手取消時由舊統籌在 `D coordinator abort` 之後做。

## 接回 session

重開機或 terminal 被關、session 還沒做完時用。先確認原 terminal 裡的程序已經結束；還在跑就回到那個 terminal，同一個 session 不開兩個程序。

| 接回 | 先查 | 在哪裡跑 |
| --- | --- | --- |
| 統籌 | `D coordinator status` 印的 session 就是要接回的那個 | 專案的管理 checkout |
| 工程師 | `D recover <issue>` 印的 session 與已落盤的成果；沒有 session 就看開工留言 | 該任務的 worktree |

啟動時的參數不會全部沿用，要重帶。`<model>`、`<effort>` 取設定的 `agents.<代理>` 裡該角色的值，`model` 是空的就省略 `--model`；專案改過 `launch` 或 `coordinator_launch` 時，以設定的參數為準。

| | Claude Code | Codex |
| --- | --- | --- |
| 統籌 | `claude --resume <session id> --model <model> --effort <effort> --autocompact 400k` | `codex resume <session id> --model <model> -c model_reasoning_effort=<effort>` |
| 工程師 | `claude --resume <session id> --model <model> --effort <effort> --settings '{"permissions":{"additionalDirectories":["<任務檔的目錄>"]}}'` | `codex resume <session id> --model <model> -c model_reasoning_effort=<effort>` |

- 工程師的命令前面加派工時的環境變數：`COMPOSE_PROJECT_NAME=task-<issue>` 與 `dispatch.launch_env` 的每一項（預設是 `CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP=1`）。
- Codex 開啟時帶過 `-s`、`--add-dir`、`-c approval_policy=never` 的，接回也要帶，見 [Codex 的沙箱](setup.md#codex-的沙箱)。
- 統籌接回後跑 `D coordinator beat --terminal <新 handle>`。印「已寫換手標記」時，新統籌沒有要接手才 `D coordinator abort`，再跑一次。
- 已退役的統籌 session 不接回：`D coordinator status` 印的是別的 session，就是已由別人接手。
- Claude 的 session 不用 Codex 接回，反過來也不行；改用另一種代理就開新 session，統籌照「換手」。

## 壓縮時保留

session 被壓縮時，摘要必須有：

- Issue／PR 單號與目前步驟
- 最近的使用者決定與留言連結
- 等待中的事（CI、回報、審查、使用者）與對應的 terminal、worktree
- 未兌現的承諾（`D commit list`）
- 自己的 session id 與 terminal handle
- 事件處理到哪個 seq（`D events list`）

## 記憶

只有統籌與使用者改代理的記憶。結案時照 PR 的「會過期的記憶」改，並同步索引。
