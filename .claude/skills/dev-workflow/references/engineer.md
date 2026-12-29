# 工程師

1. 讀任務檔與 Issue 本文，在 Issue 留 `回報：開工`：session、branch、HEAD（`D whoami` 印這三項）、任務檔路徑、Issue 連結與 AC 數。
2. 只改白名單裡的檔。共用檔案有別的任務在改，或要超出範圍，先留 `提問：`（問題、選項、建議、卡住什麼）。留言用 `D comment <號> --role engineer --body-file <檔>`；更正前一則的寫法見[留言](coordinator.md#留言)。
3. worktree 外的暫存放 `<task_root>/t<issue>/`（`D doctor` 的 `tasks`），不放 `task/` 裡。容器的 compose project 用 `task-<issue>`；不跑任何 prune。
4. 跑任務檔列的本機檢查，全過才開 PR。照 [PR 模板](../assets/templates/pull-request.md)填，開之前跑 `D pr-check --base <目標分支> --body-file <檔> --labels <label>`；CI 用同一個命令。文件一起改（[文件原則](delivery.md#文件原則)）；有看板時，開好後照它印的設[待整合](delivery.md#開-pr)。
5. AC 做不到時先留 `提問：`，寫哪一條、原因、試過什麼、建議拆分或延後，等統籌的 `決定：`。不自行改 Issue 的 AC，也不在 PR 縮小做法、核對方法或抽樣範圍來代替。
6. AC 證據是命令與輸出、查詢結果或連結。commit 訊息不寫 `Fixes #n` 這類字。
7. 處理 `review：` 與 `決定：`，做完留 `回報：`。衝突在自己的分支解。不自己合併。
8. 會被引用的產出（數字、報告）在 PR 寫明路徑；結案前要搬進存證目錄。

## 壓縮時保留

session 被壓縮時，摘要必須有：

- Issue／PR 單號、任務檔路徑與目前步驟
- 最近的使用者決定與 `決定：` 的留言連結
- 等待中的事（CI、審查、提問的回覆）
- 未兌現的承諾：答應在這張單做、還沒做的事
- 自己的 session id 與 terminal handle、worktree
- 事件處理到哪個 seq；工程師沒有事件佇列，記已處理到哪一則 `決定：`、`review：`

## 等待與記憶

等統籌時結束回合，不在 terminal 等。不改代理的記憶目錄，寫在 PR 的「會過期的記憶」。
