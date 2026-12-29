# 分流、派工、審查、合併

## 分流

`D triage <會改的路徑…>`：

| 結果 | 要什麼 |
| --- | --- |
| 1 高風險路徑（遷移、排程、部署等） | Issue、AC、worktree、PR，加獨立審查與 label |
| 2 產品路徑 | Issue、AC、worktree、PR；小的統籌可自做 |
| 3 文件、流程、純測試 | 可免 Issue，仍要 PR 與 CI |

`review.product_paths` 沒設時不會有第 3 類。結果和你對那些檔的認識不符，先改路徑設定，不要照錯的分類走。

## 建單

照[任務模板](../assets/templates/issue-task.md)，`D issue-check` exit 0、印出的「人工核對」也看過，才排進待辦（exit 5：有 AC 當日驗不完；`strict` 時欄位沒填是 exit 1）。依賴寫在「依賴的任務／資料：」，例如 `#12 合併後`。大功能用[母單](../assets/templates/issue-feature.md)，想法用[候選單](../assets/templates/issue-candidate.md)。

## 自動拒絕與人工核對

預設只自動拒絕下表中欄，都是授權、身分、不可復原的刪除、CI 與 HEAD 這類關卡。其餘印「人工核對（不擋）：…」後照做。

印出來不代表沒事：規則一樣要守，由統籌判斷，不成立就先停下來處理。沒印也要照[審查任務模板](../assets/templates/review-task.md)逐條核對。設定 `strict: true` 時，下表右欄全部改成拒絕。

| 階段 | 預設拒絕 | 預設只提醒 |
| --- | --- | --- |
| 建單、派工 | 當日驗不完的 AC（「部署後 N 天」「自然流量」「滿 N 天」等，沒寫等待理由）；同名 branch；任務檔讀不到、是空的或目錄名有引號等字元；太久沒 fetch、base 讀不到、磁碟不足、`.git` 或 worktree 位置寫不進去 | Issue 不是 open、標題前綴、欄位沒填、AC 數與空白、換別的說法寫的等待（「上線後 N 天」）、依賴；任務檔的連結、AC 數、各節、沒填的欄位與白名單；檔案衝突、名額、安靜時段、同一張單已有 worktree、base 沒列名、主線 CI 紅或未查完 |
| PR、合併 | PR 規則 a～g（AC 沒結果、高風險沒有獨立審查的 label 等）；統籌審查沒涵蓋 HEAD，或作者不可信、看不出是誰；必要檢查沒綠；主線紅；落後目標分支 | AC 只寫「通過」；高風險檔沒有「安全是因為…；證明：…」 |
| 留言、承諾、事件 | `outbound_patterns`；工程師用統籌標記；外人的留言當決定或承諾；承諾的時間、重複、資源與順序 | 類型前綴、誰能寫哪一種、一則一種、決定附提問連結、`review：` 的 head；承諾連到的留言類型；事件沒看過或沒處理完就標記 |
| 換手 | 不是現任統籌、已退役 | 有承諾沒登記 |
| 結案 | PR 沒合併、CI、AC 沒勾也沒承諾、branch 沒進目標、worktree 不乾淨、存證、保護目錄、`--extra-dir` 的名稱沒帶單號、terminal 還在用 | Issue 還開著、同類錯誤第二次還沒處理、沒勾的 AC 用別的寫法 |
| 防再犯 | 搜尋不完整；檢查在舊版不紅或新版不綠 | 規則對照表沒更新 |
| 發布 | tag 的字元、遠端不一致、那個 commit 自己的 CI；時段、執行中 job、schema、授權；回退到沒部署過的版本 | `tag_pattern`、不是 annotated、不在主線、主線最新 CI 紅 |
| 研究 | 代號用過、判不了、機制不在同義詞表、驗證段重跑、探索性回測沒有統籌決定 | 重複或疑似仍登記、固定參數、輪次順序與上限、停手後開新輪、結論用字、探索性回測四節 |
| hook | 見[hook 擋什麼](#hook-擋什麼) | 留言前綴、統籌留言沒走 `D comment`、terminal 短訊不是連結、image 與 builder prune、讀不到的本文（沒設 `outbound_patterns` 時） |

### hook 擋什麼

在工具呼叫前判斷。命令包在 `sudo`、`env`、`timeout`、`xargs`、`bash -c`、`eval`、git 或 gh 的別名裡也一樣。

| 對象 | 擋 | 改用 |
| --- | --- | --- |
| 主線與整合分支 | 推到那裡（`git push`、`git subtree push`）：寫明的、沒寫目標而目前分支或 push 設定會推到那裡的、`--all`、`--mirror`、萬用字元、變數；用 `gh api`、`curl`、graphql、GitHub MCP 工具合併、改檔、改 ref 或改規則；graphql 內容讀不到 | `git push <遠端> <自己的分支>`；`merge-check` 印的 `gh pr merge` |
| 強推、發佈 tag | `--force` 各種寫法、`+refspec`、API 的 `force`；移動或刪除推上的 tag（含 `gh release delete --cleanup-tag`） | 新的 commit、下一個 tag |
| 合併、部署 | 這個 session 剛才沒有對同一個 HEAD／tag 過檢查；squash、rebase、`--admin`、`--auto` | `merge-check`、`release check` |
| `.env`、Codex 與 Claude 的登入檔 | 命令或檔案工具提到名稱（commit 訊息也算）、重新導向、萬用字元、連結；會打開整個目錄的搜尋或複製而底下有 `.env`；印出容器環境變數的 docker 命令 | `.env.example`、`git grep`、`git commit -F <檔>` |
| 狀態檔（`<data_dir>/logs`）、工程師的記憶目錄 | 任何寫入：檔案工具、重新導向、`tee`、`cp`、`sed -i`、直譯器的 `-c` | `devflow.py`；讀可以 |
| 資料與備份、別的 compose project | 刪除、`volume rm`、volume 與 system prune | 本人授權 |

看不到的：寫成腳本檔再執行、變數或編碼拼出來的命令、經管線餵給 shell 的命令（`… | sh`）、Codex 用 `write_stdin` 送進已開啟程序的內容、程式自己開的檔。這些靠 GitHub 的主線規則（必要檢查、只收 PR、禁止強推）與檔案權限。

## 派工

1. 照[任務檔模板](../assets/templates/task-file.md)寫到 `<task_root>/t<issue>/task/task.md`。
2. `git fetch`，更新快照。
3. `D dispatch <issue> <slug> --task-file <檔> [--check]`。先加 `--check` 看完提醒再派。拒絕時列出全部原因、什麼都不建。提醒「檔案衝突」時先排順序；確定能並行就加 `--allow-overlap <理由>` 記下來。提醒主線 CI 紅時，只派修主線的任務（`--fixes-base-ci`）。
   `.git` 或 worktree 的位置寫不進去時也會先拒絕，用 `D preflight` 看缺哪裡。
4. 照印出的命令開 terminal、等閒置、讀畫面，再 `D dispatch-send`；畫面有確認框就不給送出命令。
5. 核對 `回報：開工` 的 Issue 連結與 AC 數，不符就通知重讀。

exit 3 是 worktree 已建、後面失敗：不重跑，照訊息接續。

整合分支：列進 `integration_branches`，用 `--base <分支>`；它的 CI 要和主線一樣，結案時 Issue 不會自動關。

## 開 PR

工程師開 PR，`D pr-check` 過了才開。有看板的專案（`project_number` 不是 0），`pr-check` 在本機通過後會印要設的欄位：開好 PR 後，由開 PR 的工程師把任務設成「待整合」（`text.board_merging`），並讀回。只印本文 `Closes` 的單。工具不改看板；CI 裡不印；沒有看板就沒有這一步。

### 文件原則

- 同一條規則只寫一處，其他地方放連結。
- 功能與受影響的文件在同一個 PR 更新；內容失效時，同一個 PR 刪掉它和指向它的連結。
- 規格文件只寫已確定的；過程與待辦留在 Issue。

## 審查

1. `D review-size --head <sha>`：說「獨立的審查代理」就照[審查任務模板](../assets/templates/review-task.md)寫任務檔，用 `D review-launch <pr> --task-file <檔> [--worktree <checkout>]` 印的命令開全新的 session，不用帶著目前對話的分身；否則統籌自己審。那個命令帶 `DEVFLOW_ROLE=reviewer`，hook 才不會要求它留言或當成工程師；該擋的照擋。複核加 `--since <上次 head>`。
2. 高風險路徑一定要獨立審查；和大 PR 同一個代理做即可。
3. AC 證據要是命令與輸出、查詢結果或連結；只寫「通過」不算，列必修。做法、核對方法或抽樣範圍比 AC 少，又沒有統籌的 `決定：`，也列必修。
4. 只有可信作者的留言算數：GitHub 標示的 repo 擁有者、成員、協作者，或 `review.trusted_logins` 列的帳號。別人貼上同樣的前綴與統籌標記，不能放行也不能擋；快照缺作者身分時一律未查完。
5. 逐項核對審查結果，不成立的刪掉並寫原因，再留一則 `review：`：
   - 通過：``review：可合併，必修 0 項（head `<sha>`）。``
   - 有必修：``review：必修 <N> 項，建議 <M> 項（head `<sha>`）``
   - 高風險每檔一行：`<檔>：安全是因為 <事實>；證明：<命令與輸出或測試>`。少了只會提醒，統籌要確認獨立審查真的做過

## 合併

`D merge-check <pr>`。過了才印合併命令，命令鎖住剛驗證過的目前 HEAD；HEAD 一變就要等 CI 重跑綠、重新匯入快照、再跑一次。只用 merge commit。

- 落後目標分支：`merge-check` 會印 `gh api -X PUT …/update-branch -f expected_head_sha=<head>`。照跑，CI 重跑綠再合併，不用重審。
- 能沿用原審查的只有這種 merge commit：兩個 parent、committer 是 GitHub、併進來的 commit 在目標分支上，而且本機重做同一次合併得到一樣的內容（git 2.38 以上才做得到，較舊的一律重新審查）。之後多了別的 commit、在本機併的、解過衝突、改寫過歷史的，都要重新審查，只看 `<上次 head>..<新 head>` 的非 merge commit；本機併的與解衝突的 merge commit 也要看。
- 不沿用（`review.allow_base_merge_after_review: false`）：update-branch 之後也要在新 HEAD 補一則 `review：`。
- 主線紅：先修，其他 PR 都不合併；修它的 PR 加 `--fixes-base-ci`。

## 階段收尾驗證

統籌在母單或 milestone 的每個階段收尾，或每合併約 3 個 PR 做一次。

1. 從最新的目標分支開 worktree，不在主線的 checkout 跑。
2. 用真實資料跑這個階段交付的主要流程，不用 fixture。資料取正式資料的唯讀副本，不直接對正式資料跑；沒有正式資料的專案，用實際使用時的輸入。
3. 結果留言在這個階段的母單，沒有母單就留在階段最後合併的任務單：commit、資料日期與範圍、命令與輸出、沒驗到的部分。
4. 抓到 bug 就開任務單修。修的同一個 PR 要加一條檢查，在修之前的程式會失敗、修好後通過；只修不加，審查列必修。同類錯誤第二次出現時另照[防再犯](close.md#防再犯)。CI 抓到的 bug 也一樣。
