# 分流、派工、審查、合併

## 分流

`D triage <會改的路徑…>`：

| 結果 | 要什麼 |
| --- | --- |
| 1 高風險路徑（遷移、排程、部署等） | Issue、AC、worktree、PR，加獨立審查與 label |
| 2 產品路徑 | Issue、AC、worktree、PR；小的統籌可自做 |
| 3 文件、流程、純測試 | 可免 Issue，仍要 PR 與 CI |

## 建單

照[任務模板](../assets/templates/issue-task.md)，`D issue-check` exit 0、印出的「人工核對」也看過，才排進待辦（exit 5：有 AC 當日驗不完；`strict` 時欄位沒填是 exit 1）。依賴寫在「依賴的任務／資料：」，例如 `#12 合併後`。大功能用[母單](../assets/templates/issue-feature.md)，想法用[候選單](../assets/templates/issue-candidate.md)。

## 自動拒絕與人工核對

預設只自動拒絕 stock-lab 的程式、hook 與 CI 會擋的，加上授權、身分、不可復原的刪除、CI 與 HEAD 這些安全關卡。其餘印「人工核對（不擋）：…」後照做。

印出來不代表沒事：規則一樣要守，由統籌判斷，不成立就先停下來處理。沒印也要照[審查任務模板](../assets/templates/review-task.md)逐條核對。設定 `strict: true` 時，下表右欄全部改成拒絕。

| 階段 | 預設拒絕 | 預設只提醒 |
| --- | --- | --- |
| 建單、派工 | 當日驗不完的 AC（「部署後 N 天」「自然流量」「滿 N 天」等，沒寫等待理由）；同名 branch；任務檔讀不到、是空的或目錄名有引號等字元；太久沒 fetch、base 讀不到、磁碟不足 | Issue 不是 open、標題前綴、欄位沒填、AC 數與空白、換別的說法寫的等待（「上線後 N 天」）、依賴；任務檔的連結、AC 數、各節、沒填的欄位與白名單；檔案衝突、名額、安靜時段、同一張單已有 worktree、base 沒列名、主線 CI 紅或未查完 |
| PR、合併 | PR 規則 a～g（AC 沒結果、高風險沒有獨立審查的 label 等）；統籌審查沒涵蓋 HEAD；必要檢查沒綠；主線紅；落後目標分支 | AC 只寫「通過」；高風險檔沒有「安全是因為…；證明：…」 |
| 留言、承諾、事件 | `outbound_patterns`；工程師用統籌標記；承諾的時間、重複、資源與順序 | 類型前綴、誰能寫哪一種、一則一種、決定附提問連結、`review：` 的 head；承諾連到的留言類型；事件沒看過或沒處理完就標記 |
| 換手 | 不是現任統籌、已退役 | 有承諾沒登記 |
| 結案 | PR 沒合併、CI、AC 沒勾也沒承諾、branch 沒進目標、worktree 不乾淨、存證、保護目錄、terminal 還在用 | Issue 還開著、同類錯誤第二次還沒處理、沒勾的 AC 用別的寫法 |
| 防再犯 | 搜尋不完整；檢查在舊版不紅或新版不綠 | 規則對照表沒更新 |
| 發布 | tag 的字元、遠端不一致、那個 commit 自己的 CI；時段、執行中 job、schema、授權；回退到沒部署過的版本 | `tag_pattern`、不是 annotated、不在主線、主線最新 CI 紅 |
| 研究 | 代號用過、判不了、機制不在同義詞表、驗證段重跑、探索性回測沒有統籌決定 | 重複或疑似仍登記、固定參數、輪次順序與上限、停手後開新輪、結論用字、探索性回測四節 |
| hook | 強推、動主線與 tag、沒有證據的合併與部署、刪資料、volume 與 system prune、`.env`、狀態檔、記憶目錄 | 留言前綴、統籌留言沒走 `D comment`、terminal 短訊不是連結、image 與 builder prune、讀不到的本文（沒設 `outbound_patterns` 時） |

## 派工

1. 照[任務檔模板](../assets/templates/task-file.md)寫到 `<task_root>/t<issue>/task/task.md`。
2. `git fetch`，更新快照。
3. `D dispatch <issue> <slug> --task-file <檔> [--check]`。先加 `--check` 看完提醒再派。拒絕時列出全部原因、什麼都不建。提醒「檔案衝突」時先排順序；確定能並行就加 `--allow-overlap <理由>` 記下來。提醒主線 CI 紅時，只派修主線的任務（`--fixes-base-ci`）。
4. 照印出的命令開 terminal、等閒置、讀畫面，再 `D dispatch-send`；畫面有確認框就不給送出命令。
5. 核對 `回報：開工` 的 Issue 連結與 AC 數，不符就通知重讀。

exit 3 是 worktree 已建、後面失敗：不重跑，照訊息接續。

整合分支：列進 `integration_branches`，用 `--base <分支>`；它的 CI 要和主線一樣，結案時 Issue 不會自動關。

## 審查

1. `D review-size --head <sha>`：說「獨立的審查代理」就用[審查任務模板](../assets/templates/review-task.md)派一個全新的代理，不用帶著目前對話的分身；否則統籌自己審。複核加 `--since <上次 head>`。
2. 高風險路徑一定要獨立審查；和大 PR 同一個代理做即可。
3. AC 證據要是命令與輸出、查詢結果或連結；只寫「通過」不算，列必修。
4. 逐項核對審查結果，不成立的刪掉並寫原因，再留一則 `review：`：
   - 通過：``review：可合併，必修 0 項（head `<sha>`）。``
   - 有必修：``review：必修 <N> 項，建議 <M> 項（head `<sha>`）``
   - 高風險每檔一行：`<檔>：安全是因為 <事實>；證明：<命令與輸出或測試>`。少了只會提醒，統籌要確認獨立審查真的做過

## 合併

`D merge-check <pr>`。過了才印合併命令，命令鎖住剛驗證過的目前 HEAD；HEAD 一變就要等 CI 重跑綠、重新匯入快照、再跑一次。只用 merge commit。

- 落後目標分支：`merge-check` 會印 `gh api -X PUT …/update-branch -f expected_head_sha=<head>`。照跑，CI 重跑綠再合併，不用重審。
- 能沿用原審查的只有這種 merge commit：兩個 parent、committer 是 GitHub、併進來的 commit 在目標分支上。之後多了別的 commit、在本機併的、解過衝突、改寫過歷史的，都要重新審查，只看 `<上次 head>..<新 head>` 的非 merge commit；本機併的與解衝突的 merge commit 也要看。
- 不沿用（`review.allow_base_merge_after_review: false`）：update-branch 之後也要在新 HEAD 補一則 `review：`。
- 主線紅：先修，其他 PR 都不合併；修它的 PR 加 `--fixes-base-ci`。
