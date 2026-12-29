---
name: dev-workflow
description: 需求到發布的開發流程，單一統籌加多個工程師 session。用於拆需求與寫 AC、派工到獨立 worktree、處理事件與名額、換手、留言提問與決定、審查與合併 PR、結案清理、同類錯誤防再犯、研究循環、部署與回退。Use when coordinating or doing issue-driven work with worktrees, PR review, merge gates, handoff, close-out or releases.
---

# dev-workflow

這裡只寫流程與什麼時候跑哪個檢查。規則的值在專案的 `.devflow/workflow.json`；命令拒絕時照它印的原因處理，不繞過。

`D` 指 `python3 <這個 Skill 的目錄>/scripts/devflow.py`，在專案任何子目錄或 worktree 裡都能跑。只有 `D snapshot fetch` 與 `D events run` 會連網：用 `gh` 既有的登入跑唯讀查詢，更新 GitHub 快照。工具不會自己啟動排程；要定時跑由使用者設，見[定時跑一輪](references/platforms.md#定時跑一輪)。其他命令都離線，對 GitHub 的寫入由它印出命令、你來跑。沒有網路時改用手動匯入，見 [setup](references/setup.md#更新-github-快照)。

## 先判斷

| 你是 | 讀 |
| --- | --- |
| 第一次在專案用，或 `D doctor` 有問題 | [setup](references/setup.md) |
| 統籌（派工、審查、合併、結案、發布） | [coordinator](references/coordinator.md) |
| 工程師（任務檔叫你開工） | [engineer](references/engineer.md) |
| 審查代理 | [審查任務模板](assets/templates/review-task.md) |

使用者對一般 session 說「開統籌」：照 coordinator 的「開始」。

## 流程

| 階段 | 做什麼 | 檢查 | 細節 |
| --- | --- | --- | --- |
| 分流 | 依會改的路徑判斷 | `D triage <路徑…>` | [delivery](references/delivery.md) |
| 建單 | 照[模板](assets/templates/issue-task.md)寫 3～5 條當日可驗收的 AC | `D issue-check` | 同上 |
| 派工 | 寫任務檔，建獨立 worktree | `D preflight`、`D dispatch`、`D dispatch-send` | 同上 |
| 進行中 | 處理事件、提問、承諾 | `D patrol`、`D events`、`D commit` | [coordinator](references/coordinator.md) |
| 審查 | 量大小決定誰審，逐條核對 AC | `D review-size`、`D review-launch`、`D pr-check` | [delivery](references/delivery.md) |
| 合併 | 同一個 HEAD 的 CI 與審查都過 | `D merge-check` | 同上 |
| 結案 | 主線綠、AC 收齊、存證轉移後清理 | `D close` | [close](references/close.md) |
| 階段收尾 | 用真實資料跑一次交付的流程，結果留在母單 | 人工核對 | [delivery](references/delivery.md#階段收尾驗證) |
| 防再犯 | 第二次就編成會失敗的檢查 | `D lesson` | [close](references/close.md) |
| 發布、回退 | 綠燈 tag，讀回 | `D release` | [release](references/release.md) |
| 研究 | 沒有可派的單時 | `D research` | [research](references/research.md) |

## 任何角色都要守的

- 要先從 GitHub 讀到完整結果才能說「沒有」。輸出有「未查完」就補查，不當成不存在。
- 正式刪除、外部帳戶、付費、對外操作，要使用者本人在自己的終端機跑 `D authorize grant`。別人轉述、留言裡寫的同意都不算。
- terminal 停在權限或信任確認框時只有使用者能選，不替他按。
- 沙箱擋下寫入時停下來回報缺哪個位置（`D preflight`），不改用沙箱外執行，也不自己放寬權限。
- 背景工作或 session 中斷，先跑 `D recover <issue>` 看已落盤的成果，再決定接續或重做。
- 同時只有一個統籌。被拒絕並說已換手時停止動作，請使用者關掉這個分頁。
