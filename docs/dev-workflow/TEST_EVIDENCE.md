# 測試證據

自動測試在暫存目錄、自己的 `HOME`、本機 bare repo 上跑，沒有連網、沒有讀寫使用者的檔。真實環境的結果見[實際接通](#實際接通)。

| 命令 | 結果 |
| --- | --- |
| `python3 tests/dev-workflow/run.py`（3.9.6），macOS | 169 項通過 |
| `python3.12 tests/dev-workflow/run.py`（3.12.16），macOS | 169 項通過 |
| GitHub Actions `CI`：Python 3.9 與 3.12、引擎的 node 測試，ubuntu-24.04 | 通過，見[實際接通](#實際接通) |
| `python3.12 -B tests/dev-workflow/compare_stock_lab.py <stock-lab>` | 預設設定（用 `stock-lab` 範本）和 stock-lab 自己的程式：原比對 17,212 筆不同 0，追加的 AC 寫法 4,808 筆不同 0（stock-lab `575058c4`）。`strict` 開啟時原比對多擋 2,406 筆（只寫「通過」2,400、上線後 6），追加的多擋 1,946 筆，沒有少擋。引用的 6 列 GUARDRAILS 強制手段仍是「無」 |
| 拿掉或改掉一條關卡、提醒再跑對應測試，共 101 條 | 都變紅；在收進這個 repo 之前跑的，之後新增的測試不在內 |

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

## 實際接通

2026-12-27～28，macOS、Claude Code 2.1.358、Orca 1.4.323，用這個 Skill 做 [#1](https://github.com/YiCheng0608/workflow/issues/1) 與 [PR #2](https://github.com/YiCheng0608/workflow/pull/2)。Skill 裝在暫存位置，狀態放暫存資料目錄。

| 範圍 | 結果 |
| --- | --- |
| 安裝、設定 | 從本機 clone 安裝後刪掉來源；`init`、`doctor`、`triage`、`issue-check` 通過；已安裝時要 `--replace` 才更新 |
| 派工 | 真實 `orca worktree create` 從最新主線建 worktree，沒有 parent；重派被拒 |
| Orca 交接 | 照印出的命令開工程師 session，讀畫面、送任務、收到[開工回報](https://github.com/YiCheng0608/workflow/issues/1#issuecomment-8124204202)；[審查](https://github.com/YiCheng0608/workflow/pull/2#issuecomment-8124402749)留言後以 `notify` 喚醒，工程師修完推上 |
| 確認框 | 真實的信任確認框：`notify` 拒絕送字 |
| 統籌換手 | `handoff` 印的命令開新 session，`take-over` 成功，舊 session 的寫入被拒 |
| hook，Claude Code session | 擋下：強推、直推主線、讀 `.env`（Bash 與 Read）、裸 stash、`clean -x`、不能送出的留言、沒過關卡的合併、代理自己授權、主線上改檔、沒有 `--no-parent` 的 worktree、退役 session 的每個工具。放行：一般讀寫、合規留言、推自己的分支。提醒會顯示在互動畫面；回合結束沒留言會提醒一次 |
| GitHub Actions 的 `required`、`pr` | [CI](https://github.com/YiCheng0608/workflow/actions/runs/52134759535) 綠；[缺欄位](https://github.com/YiCheng0608/workflow/actions/runs/52134797313) 紅、[補回](https://github.com/YiCheng0608/workflow/actions/runs/52134853974) 綠；[缺 label](https://github.com/YiCheng0608/workflow/actions/runs/52133704610) 紅 |
| 真實 PR 的 `merge-check` | 沒有審查、審查有必修、CI 沒跑完、本文缺欄位、快照過期都拒絕。審查對不上 HEAD：真實快照的本機副本加一則舊 HEAD 的審查後拒絕，沒有貼上 GitHub |

合併之後的階段沒有對真實 PR 做，改在隔離的暫存專案跑：真實 git、bare 遠端，CI 結論由在該 commit 執行檢查得出，GitHub 的回應用本機 JSON 代替。106 次命令都符合預期：第一個加入 CI 的 PR、審查與證據過期、合併、主線變紅、修復、update-branch、存證、結案清理、防再犯、發布、部署命令、讀回、回退、換手。

## 沒有接通

- 沒有合併過真的 PR，`close` 沒有對真的 GitHub 與 `orca worktree rm` 跑過。
- 本人授權只驗了拒絕；同意要由使用者在互動終端機輸入。
- Codex 沒有實測。Linux 只有 CI 跑過測試；Windows 沒有實測。
- 主線規則（必要檢查、禁止強推）要由使用者在 GitHub 設。
- 沒有正式部署、沒有常駐輪詢：事件要由統籌或另外的排程定期匯入快照並跑 `events poll`。

## 已知限制

- 預設只提醒的規則，代理或統籌可以不理會提醒繼續做；程式不記錄提醒有沒有處理。
- hook 的提醒以 JSON 的 `systemMessage` 與 `additionalContext` 輸出，Claude Code 會顯示；Codex 可能不顯示。
- 沒設 `outbound_patterns` 時，hook 讀不到的留言本文只提醒、不擋，和 stock-lab 相同。
- hook 看命令文字：寫成腳本檔再執行、或用變數拼出來的命令看不到。
- 授權紀錄是本機檔案，能寫資料目錄的程序可以偽造；它防誤做，不防惡意。
- 改 PR 的目標分支後 `required` 不會重跑，要關掉再重開 PR 或推 commit，和 stock-lab 的手冊相同；stock-lab 的 `pr` 檢查會擋，這裡不會。
- 專案搬家後，git 記的 worktree 絕對位置要用 `git worktree repair` 修。
