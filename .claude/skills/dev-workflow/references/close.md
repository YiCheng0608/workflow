# 結案與防再犯

## 結案

1. 合併後 `git fetch`、更新快照。PR 合併後 Issue 會自動關閉，不在 open 清單裡：另外用 `gh issue view <issue> --repo <owner/name> --json number,title,state,url,body,labels,comments > <檔>` 取得，再 `D snapshot import --add --thread <檔>`。等主線在 merge commit 上綠。紅的先修，不能結案；修它的 PR 用同一張單的 `task/<issue>-…` 分支，修好後各 worktree 都以 `D close <issue> --slug <slug> --pr <修好的 PR>` 結案，因為原本那個 merge commit 的 CI 會一直是紅的。
2. 照 PR 證據勾 Issue 的 AC。留到之後的 AC 要有寫出 `AC-<n>` 的統籌承諾。
3. 在管理 checkout 跑 `D close <issue> [--extra-dir <PR 寫的暫存目錄>]…`：只檢查，列出會刪什麼。暫存目錄（或家目錄底下的某層上層）名稱要帶 `t<單號>`、`task-<單號>` 或 `issue-<單號>`，例如 `t5-logs`、`app-task-5`，只有數字不算；其他的由使用者自己刪。
4. 說有被引用的檔時，照原名搬到存證目錄 `<evidence>/<issue>/` 並寫 `SHA256SUMS`。真的不留才用 `--no-evidence-needed <理由>`。
5. 確認後加 `--apply`（`.git`、worktree 或暫存的位置寫不進去時先拒絕，不會刪到一半）：刪本機的 worktree、branch 與暫存目錄，再讀回。
6. 做它印的其餘事項：任務的容器與 volume、看板、記憶。存證檢查過了才清容器。

| exit | 意思 |
| ---: | --- |
| 1 | 前提不符，什麼都沒刪 |
| 2 | 快照過期或缺這張單：照第 1 步補 |
| 3 | 刪到一半失敗；修好後同一個命令加 `--pr <n>` 續跑 |
| 5 | 有 AC 沒勾也沒承諾 |

印「人工核對（不擋）」時先處理再加 `--apply`：Issue 還開著就照印的命令關；沒照 `- [ ] AC-<n>` 寫的 AC，自己確認已完成或有承諾；同類錯誤第二次還沒處理，先跑下面的 `lesson task` 或 `lesson prove`。

## 防再犯

對照這次的審查、CI 失敗與使用者糾正，每件照下面做。固定字串用指令、檔名或錯誤訊息裡的字，之後才查得到。

### 找先例

1. 查三個地方，關鍵字換成固定字串：
   - commit：`git log --all --oneline -i --grep="<關鍵字>"`。
   - Issue、PR 與留言：`gh search issues "<關鍵字>" --repo <owner/name> --include-prs --limit 100 --json number,title,url`，再用 `gh issue view <號> --repo <owner/name> --json comments --jq '.comments[] | "\(.createdAt) \(.url) \(.body)"'` 讀留言。搜尋會帶出不相干的單，讀過內容才算先例；滿 100 筆就換更精確的字再查。
   - 代理的記憶：Claude Code 是 `~/.claude/projects/*/memory/`。只讀，要改的寫進 PR 的「會過期的記憶」。
2. 列成先例清單，每列一次發生，包含這一次。連結要能點開：

   | 日期 | 連結 | 發生了什麼 | 當時的處理 |
   | --- | --- | --- | --- |

3. 跑 `D lesson record --key <固定字串> --url <留言>`。它要你先搜尋「第一次」留言，搜尋不完整就不判定。
   - 只有一次：在原 Issue 或 PR 留言就停，不寫檢查。第一行寫 `第一次：<固定字串>`，第二行起寫發生了什麼與連結。
   - 第二次：編成會失敗的檢查，照下面做。命令說第一次、清單卻有先例時，把先例的留言也用 `record` 記一次。
   - 對照表已列、強制手段是「無」的規則再犯：直接算第二次，加 `--known-rule`，不必找先例。

要另建任務時跑 `D lesson task --key … --issue <n>`，把先例清單放進那張 Issue。

### 選層

由上往下選第一個做得到的層。選到第 N 層時，前面每一層各寫一句為什麼做不到；先例清單與選層理由寫進 PR 的「做了什麼」。

| 層 | 做法 |
| --- | --- |
| 架構 | 改設計，讓錯誤無法發生。也要配一個測試，設計被改回去時會紅 |
| 型別 | 用型別或資料結構，讓錯誤無法表達 |
| lint／CI | 加一條會失敗的規則 |
| 測試 | 錯誤重現就會紅的測試 |
| 文件 | 只能靠人守。寫在執行那一步會讀到的地方，附一個真實的失敗範例；對照表的強制手段寫「無」 |

### 寫檢查並證明

1. 檢查放在 CI 會跑的地方，本機與 CI 用同一個命令。只產生報告、不會失敗的不算。
2. 失敗訊息要指出哪個檔、違反哪條規則，看訊息就知道改哪裡。
3. 同一個 PR 更新規則對照表（`lessons.table`）。還沒有表時，把[範本](../assets/templates/guardrails.md)複製到專案、設好 `lessons.table`；維護規則寫在範本裡。
4. commit 後跑 `D lesson prove --key … --layer … --base <修正前> --path <修正的程式> -- <檢查命令>`。它在暫存 worktree 證明舊版會紅、新版會綠；輸出貼進 PR。文件層沒有檢查可以證明，它不收，用 `lesson task` 交給改文件的任務。
5. 檢查落地後會過期的記憶，在 PR 的「會過期的記憶」寫檔名與改法。

第二次沒處理前，相關的單不該結案：`D close` 會提醒，`strict` 時拒絕。
