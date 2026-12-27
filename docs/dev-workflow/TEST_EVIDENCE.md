# 測試證據

2026-12-27，macOS。全部在暫存目錄、自己的 `HOME`、本機 bare repo 上跑，沒有連網、沒有讀寫使用者的檔。

| 命令 | 結果 |
| --- | --- |
| `python3 tests/dev-workflow/run.py`（3.9.6） | 161 項通過 |
| `python3.12 tests/dev-workflow/run.py`（3.12.16） | 161 項通過 |
| `python3.12 -B tests/dev-workflow/compare_stock_lab.py <stock-lab>` | 預設設定（用 `stock-lab` 範本）和 stock-lab 自己的程式：原比對 17,199 筆不同 0，追加的 AC 寫法 4,808 筆不同 0（基準 `dd808f12`；`e90bfafc` 是 17,206 筆不同 0）。`strict` 開啟時原比對多擋 2,406 筆（只寫「通過」2,400、上線後 6），追加的多擋 1,946 筆，沒有少擋。引用的 6 列 GUARDRAILS 強制手段仍是「無」 |
| 拿掉或改掉一條關卡、提醒再跑對應測試：這次 58 條，先前的關卡 43 條 | 都變紅（43 條是在前一個 commit 跑的） |

比對涵蓋：stock-lab 全部追蹤檔的分流、PR 規則 a～g 的組合、AC 等待字樣、題目索引的概念與重複判定、審查後 0～3 個 commit 的 156 種排列（沿用 4 種、拒絕 152 種，和 `slots.py` 的 `merge_only` 一致）。

## 主要情境

| 要求 | 測試 |
| --- | --- |
| 兩個不同布局的專案（主線名、遠端名、來源目錄、資料與 worktree 位置都不同），中文與空格，異地啟動，專案與 Skill 搬走且原位置不留，走完派工到結案 | `test_lifecycle.Lifecycle` |
| 專案與 Skill 各自單獨搬移、環境變數與本機設定的優先序、同名專案不共用狀態 | `test_paths` |
| Skill 裡沒有寫死的本機路徑、只用標準庫、不用網路模組 | `test_paths.Source` |
| 唯一統籌、換手、承諾、事件、留言、巡邏 | `test_coordination` |
| 驗收、派工、衝突、名額、PR、合併、結案、防再犯 | `test_delivery` |
| 沿用審查：update-branch 後放行並鎖新 HEAD；一般 commit、本機併、別的分支、網頁改檔、改寫歷史、丟掉審過的 commit、新 HEAD 的 CI 沒綠、嚴格模式都拒絕；高風險檔與整合分支同樣適用 | `test_delivery` 的 `ReusedReview`、`ReusedReviewOnIntegration`、`StrictReview`、`RiskyMerge` |
| 只靠人守的規則兩種模式：同一個動作 `strict` 拒絕、預設印提醒並照做。涵蓋派工、合併、留言、承諾、事件、換手、結案、防再犯、發布、研究、hook | 各檔用 `Flow.by_hand` 的測試、`HookCase.noted`、`StrictIntake`、`StrictPullRequest`、`StrictMerge` |
| 預設模式仍拒絕的關卡：獨立審查 label、統籌審查、CI、HEAD、授權、冒用統籌標記、出站檢查、刪資料與 volume prune、tag 自己的 CI、當日驗不完的 AC、驗證段重跑 | `RiskyMerge`、`Merge`、`Close`、`Authorize`、`Hook`、`Release`、`Dispatch`、`Research` |
| 發布、回退、授權、研究、hook | `test_operations` |
| 手冊的命令、連結、設定鍵、模板都能用 | `test_docs` |

## 沒有接通

這一節是 Skill 收進本 repo 之前的狀態；之後在 GitHub Actions 的結果見 `CI` 與 `PR` 兩個 workflow 的 run。

- 沒有對真的 GitHub 跑過：`gh` 命令只印出來，快照用假資料測。
- 沒有對真的 Orca 跑過：`orca worktree create` 與 `terminal list` 用假程式測；`orca worktree rm` 沒有測試，命令寫法照 stock-lab。
- 沒有裝進任何代理：hook 以 stdin 測過，沒有在 Claude Code 或 Codex 的實際 session 觸發。
- CI 範例沒有在 GitHub Actions 跑過；主線規則（必要檢查、禁止強推）要由使用者在 GitHub 設。
- 沒有部署、沒有常駐輪詢：事件要由統籌或另外的排程定期匯入快照並跑 `events poll`。
- Windows 與 Linux 沒有實測。

## 已知限制

- 預設只提醒的規則，代理或統籌可以不理會提醒繼續做；程式不記錄提醒有沒有處理。
- hook 的提醒以 JSON 的 `systemMessage` 與 `additionalContext` 輸出，格式照 Claude Code 文件，沒有在實際 session 確認會顯示；Codex 可能不顯示。
- 沒設 `outbound_patterns` 時，hook 讀不到的留言本文只提醒、不擋，和 stock-lab 相同。
- hook 看命令文字：寫成腳本檔再執行、或用變數拼出來的命令看不到。
- 授權紀錄是本機檔案，能寫資料目錄的程序可以偽造；它防誤做，不防惡意。
- 專案搬家後，git 記的 worktree 絕對位置要用 `git worktree repair` 修。
