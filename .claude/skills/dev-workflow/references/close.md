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

對照這次的審查、CI 失敗與使用者糾正，每件跑一次 `D lesson record --key <固定字串> --url <留言>`。它要你先搜尋「第一次」留言，搜尋不完整就不判定。

- 第一次：留言第一行寫 `第一次：<固定字串>`。
- 第二次：編成會失敗的檢查。由上往下選第一個做得到的層：架構、型別、lint／CI、測試、文件。
  - 交給任務：`D lesson task --key … --issue <n>`。
  - 做好後：`D lesson prove --key … --layer … --base <修正前> --path <修正的程式> -- <檢查命令>`。它在暫存 worktree 證明舊版會紅、新版會綠。
  - 同一個 PR 更新規則對照表（`lessons.table`）與會過期的記憶。

第二次沒處理前，相關的單不該結案：`D close` 會提醒，`strict` 時拒絕。對照表已列、只靠人遵守的規則再犯，加 `--known-rule` 直接算第二次。
