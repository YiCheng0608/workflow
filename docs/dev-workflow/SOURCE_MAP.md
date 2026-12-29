# 來源對照

來源是 stock-lab `master` 的 `dd808f12`（只讀，未修改；到 `e90bfafc` 為止，下列規則、腳本與 CI 都沒有再改）；標 `d1d72102` 的列來自那個 commit。「擋」欄：**命令**＝流程命令拒絕、**hook**＝代理工具呼叫前擋下、**CI**＝同一個命令在 CI 跑、**提醒**＝印「人工核對（不擋）」、只靠人遵守，`strict` 時才拒絕，逐項見[只靠人守的規則](#只靠人守的規則)。

## stock-lab 規則

| 規則 | 來源 | 這裡 | 擋 |
| --- | --- | --- | --- |
| 分流三類、高風險路徑 | `docs/WORKFLOW.md`「分流」、`tools/ci/stock_lab_checks.py` | `triage`；`intake.py` | 命令、CI |
| Issue 欄位、3～5 條 AC、當日可驗收與等待理由 | `docs/templates/issue-task.md`、`tools/ops/commitments.py`（`waiting_ac`） | `issue-check`、`dispatch`；`intake.py` | 命令（當日驗不完）、提醒（其餘） |
| 獨立 worktree、最新 base、任務檔、磁碟、確認框、送出不重送 | `tools/ops/dispatch.sh` | `dispatch`、`dispatch-send`；`dispatch.py` | 命令、hook（`--no-parent`） |
| 並行 3 個、占不占名額、依賴 | `tools/ops/slots.py`、`docs/COORDINATOR.md` | `patrol`、`dispatch`；`slots.py` | 提醒 |
| 共用檔案先協調 | `docs/WORKFLOW.md`「任務流程」3 | 白名單與實際改動比對；`dispatch.py` | 提醒 |
| 唯一統籌、心跳、換手、退役 | `docs/COORDINATOR.md`、`tools/ops/take_over.sh`、`coordinator_lib.sh` | `coordinator …`；`coordinator.py` | 命令、hook |
| 換手條件自動偵測 | `tools/ops/compact_hook.sh`、`tools/ops/session_cost.py`、`docs/ops/COORDINATOR_REFERENCE.md`「換手偵測」（`d1d72102`） | `patrol`、`coordinator beat`；`coordinator.py`、`guard.py`（`PostCompact`） | 提醒（exit 10） |
| 換手空窗 | `docs/ops/COORDINATOR_REFERENCE.md`「執行換手」（`d1d72102`） | [coordinator](../../.claude/skills/dev-workflow/references/coordinator.md)「換手空窗」 | 只寫在手冊；舊統籌的統籌寫入由命令擋 |
| 接手先讀現況頁，動作前再讀原文 | `tools/ops/overview.py`、`docs/ops/COORDINATOR_REFERENCE.md`「開啟命令」的接手文與 `patrol.sh --overview` 的說明（`d1d72102`） | `patrol --overview`、`coordinator take-over` 印的命令；`overview.py`；`coordinator.md`「讀現況頁」 | 頁面只讀，不改離開碼；先讀頁面與原文只寫在手冊 |
| 接回統籌與工程師 session | `docs/ops/COORDINATOR_REFERENCE.md`「resume 統籌」「工程師 terminal 與 resume」、`docs/ops/AGENT_PROVIDERS.md`（`d1d72102`） | 同上「接回 session」 | 只寫在手冊；退役的 session 由命令、hook 擋 |
| 壓縮時保留 | `AGENTS.md`「上下文壓縮時保留」（`d1d72102`） | `coordinator.md`、`engineer.md`「壓縮時保留」 | 只寫在手冊 |
| 事件分級、去重、喚醒 | `tools/ops/event_queue.py`、`stock_lab_events.py` | `events …`；`events.py` | 命令 |
| 一次抓完 GitHub 狀態：每次呼叫有時限，沒讀到就寫「未查完」 | `tools/ops/monitor.sh`（`gh_call`、`MONITOR_CALL_TIMEOUT`）、`tools/ops/patrol.sh`（提問的 GraphQL 查詢）（`d1d72102`） | `snapshot fetch`，同時跑 `snapshot commands` 那份唯讀查詢；離線時 `snapshot import`；`snapshot.py` | 命令（任一查詢不成就 exit 2、不換快照；快照過期或未查完時後面的命令不判定） |
| 自動跑一輪並叫醒統籌：同時只有一個、每個呼叫有時限、確認框不送、只送固定短訊、急件每輪重試 | `tools/ops/monitor.sh`、`tools/ops/orca_wake.sh`、`docs/ops/MONITOR.md`（`d1d72102`） | `events run`；`monitor.py`，判定與 `events poll` 共用 `events.py`，畫面與 Chat 狀態的檢查共用 `talk.py`（`screen_problem`、`chat_state`）；[定時跑一輪](../../.claude/skills/dev-workflow/references/platforms.md#定時跑一輪) | 命令（不能送就不送並記失敗）；要不要定時跑只寫在手冊，由使用者自己設 |
| 統籌承諾 | `tools/ops/commitments.py`、`commit.sh` | `commit …`；`commitments.py` | 命令 |
| 留言前綴、提問連決定、先留言後短訊 | `docs/WORKFLOW.md`「留言類型」、`tools/ops/comment.sh` | `comment`、`notify`、`questions`；`talk.py` | 提醒；出站檢查與統籌標記由命令、hook 擋 |
| 更正或撤回留言的第一行 | `docs/WORKFLOW.md`「留言類型」（`d1d72102`） | `coordinator.md`「留言」；`comment` 照一般前綴收 | 只寫在手冊 |
| 回合結束要留言 | `tools/ops/turn_hook.cjs` | `hook`；`guard.py` | hook（提醒一次） |
| PR 規則 a～g | `tools/ci/checks.py`（`pr_errors`） | `pr-check`；`review.py` | 命令、CI |
| AC 不自行降低 | `AGENTS.md`「AC 不自行降低」、`docs/WORKFLOW.md`「失敗處理」（`d1d72102`） | `engineer.md`；[審查任務模板](../../.claude/skills/dev-workflow/assets/templates/review-task.md)與 `delivery.md`「審查」核對 | 只寫在手冊 |
| 階段收尾用真實資料驗證；抓到 bug 時同一個 PR 加會先失敗的檢查 | `docs/WORKFLOW.md`「任務流程」、`docs/ops/WORKFLOW_REFERENCE.md`「gate 收尾」（`d1d72102`） | [delivery](../../.claude/skills/dev-workflow/references/delivery.md)「階段收尾驗證」 | 只寫在手冊 |
| 開 PR 後看板設「待整合」 | `docs/WORKFLOW.md`「欄位與唯一來源」、「任務流程」5（`d1d72102`） | `text.board_merging`；`pr-check` 在本機印步驟；`review.py` | 只印步驟，不改看板 |
| 文件原則：同一規則只寫一處、功能與文件同一個 PR、規格只寫確定的 | `AGENTS.md`「文件」（`d1d72102`） | `delivery.md`「文件原則」 | 只寫在手冊 |
| 大 PR 門檻、審查留言、獨立審查 | `docs/WORKFLOW.md`「Review 與合併」、`docs/templates/review-task.md` | `review-size`、`merge-check`；`review.py` | 命令 |
| 審查後只有 update-branch 併入目標分支時沿用原審查 | 見[沿用審查的例外](#沿用審查的例外) | `merge-check`；`review.py`（`covers`）、`slots.py`（`only_base_merges`） | 命令 |
| 只用 merge commit、必要檢查綠、主線紅先修 | 同上 | `merge-check`；`review.py`、`guard.py` | 命令、hook |
| 結案前提、保護目錄、存證 | `tools/ops/close_task.sh` | `close`；`close.py` | 命令 |
| 第二次編成檢查、先紅後綠 | `.claude/skills/encode-lesson` | `lesson …`；`lesson.py` | 命令（先紅後綠）、提醒（結案） |
| 找先例：查 commit、Issue、留言與記憶，列日期、連結與當時的處理；只有一次就只留「第一次：」 | `.claude/skills/encode-lesson/SKILL.md` 第 1 步（`d1d72102`） | [close](../../.claude/skills/dev-workflow/references/close.md)「找先例」；`lesson record` | 命令（沒搜尋不判定）；清單只寫在手冊 |
| 選層理由：前面每一層寫為什麼做不到，架構層也配測試；檢查放在 CI 會跑的地方 | 同上，第 2、3 步（`d1d72102`） | `close.md`「選層」「寫檢查並證明」 | 只寫在手冊 |
| 規則對照表：規則、強制手段、檔案；只靠人守的寫「無」，錯誤不可能再發生時刪列 | 同上，第 5 步；`docs/GUARDRAILS.md`（`d1d72102`） | [範本](../../.claude/skills/dev-workflow/assets/templates/guardrails.md)；`lessons.table`、`lesson prove` | 提醒（這次沒更新） |
| 研究循環、查重複、重開、停手 | `.claude/skills/research-loop`、`tools/research/topic_index.py` | `research …`；`research.py` | 命令（查重複的 exit 碼）、提醒（登記） |
| 判定版本、多重比較、驗證段一次、結論用字 | `docs/spec/evidence.md` | 同上 | 命令、提醒（登記輪次、結論用字） |
| tag、部署時段、執行中 job、schema、讀回、回退、備份先新後舊 | `docs/RELEASE.md`、`tools/ops/deploy.sh` | `release …`；`release.py` | 命令、hook |
| 強推、stash、clean、刪資料、compose、`.env`、管理 checkout、記憶目錄 | `tools/ops/agent_guard.cjs`、`stock_lab_guard.cjs`、`docs/GUARDRAILS.md` | `hook`；`guard.py`、`shell.py`、`remote.py`、`envfiles.py` | hook |

環境值（時段、路徑、資源、job 名稱）都在 `assets/profiles/stock-lab.json`，預設是空的。

## 交付規則的實際事件

上表寫的是規則來源。下面是在 stock-lab 的紀錄裡查到的實際情形；沒有找到的，不當成發生過的事故。

| 規則 | 實際事件 |
| --- | --- |
| AC 不自行降低 | 有。`stock-lab PR #1473` 把 AC 要的「人工逐列核對」改成每家抽 3 列，審查列為必修；統籌決定 AC 不改，改抽能逐列全核的公司 |
| 階段收尾驗證 | 有做，但沒有照「約 3 個 PR」的頻率：`stock-lab #1818` 一次涵蓋 63 個前後端 PR，`stock-lab #1886` 涵蓋 10 個 |
| 開 PR 後設「待整合」 | 沒有找到事故，只有規則 |
| 文件原則 | 沒有找到事故，只有規則 |
| 換手條件自動偵測 | 有三次。`stock-lab #534`：換手提示被濾掉，壓縮 6 次才換手（門檻 2 次），之後以離開碼表示；`stock-lab #811`：子代理的壓縮算進統籌，實際 1 次算成 2 次而提早換手；`stock-lab #958`：context 門檻 450,000 高於約 367,000 的自動壓縮點，從未觸發，改成 320,000 |
| 接手讀現況頁 | 沒有找到因為接手沒讀全而出的事故。起因是量：`stock-lab #804` 記錄接手要讀約 436 KB，其中 open 的單約 340 KB。同一張單的比對發現只讀第一行會漏掉寫在內文的更正（`stock-lab #702`），所以動作前要讀原文 |
| 找先例 | 有。`stock-lab #1865`：讀研究 DB 開檔失敗，查出從 `stock-lab #486` 起共 8 次，前幾次多半各自改掛載或連線方式繞過；這次改成共用入口加檢查 |
| 選層理由 | 有。`stock-lab #1275`：結案時漏勾 AC 兩次（`stock-lab #1043`、`stock-lab #1147`），PR 逐層寫出架構、型別、lint／CI 為什麼做不到，選在結案命令擋下並配測試；`stock-lab #1865` 選架構層，也配了測試 |
| 一次抓完 GitHub 狀態 | 有一件相關的。`stock-lab #1613`：monitor 每輪拖到 5～15 分鐘，當時的紀錄看不出卡在哪。之後量 3 小時沒有重現：一輪的時間主要花在 Orca 的清單呼叫，主機重負載時所有呼叫一起變慢；清單改和 `gh` 同時跑並另設時限，launchd 的 `ProcessType` 換成 `Interactive` 後，3 小時內相鄰兩輪最長 99 秒。沒有找到因為 `gh` 只讀到一部分而誤判的事故 |
| 喚醒前看確認框 | 有。`stock-lab #720`：統籌停在確認框約 24 分鐘，喚醒都記成「沒有閒置」，沒有人知道；之後另記原因並通知使用者。`stock-lab #873`：兩個工程師各停約 7 小時沒有事件 |
| 沒有人叫醒 | 有。`stock-lab #1582`：名額空了約 8 小時與一整夜，事件被當成重複。承諾到期也記事件，來自 `stock-lab #1894` 的審查提出的預防性修改，沒有找到承諾到期沒人叫醒的事故 |
| 一輪被中止時的鎖與子程序 | 有相關的。`stock-lab #1829`：CI 偶發紅（結束碼 1 與 -6）；查原因時重現出 TERM 被吃掉、鎖留著，之後連收兩個 TERM 也會刪鎖。沒有在正式環境遇過 |
| 沒送出的草稿被一起送出 | 沒有找到事故。用測試 terminal 實測 Orca 會把草稿列在 `draft`、不在畫面內容裡，才加上檢查 |
| 規則對照表 | 有更新的紀錄：上面兩張單都在 `docs/GUARDRAILS.md` 補了一列。沒有找到因為漏更新而出的事故 |

## 統籌追加的要求

| 要求 | 做法 |
| --- | --- |
| Skill 只寫流程與何時檢查 | [SKILL.md](../../.claude/skills/dev-workflow/SKILL.md) 與 `references/`；規則在程式與設定 |
| 規則單一來源、可設定 | 設定鍵見 `references/config.md`；測試檢查每個鍵都有用到、手冊寫的鍵都存在 |
| 平台差異列附錄 | `references/platforms.md` |
| 換手後拒絕舊寫入 | 每個統籌寫入在鎖內核對現任；hook 擋退役 session 的所有工具 |
| 承諾落盤與到期 | 只增不改的承諾檔；到期成為事件，未兌現每 24 小時再提醒 |
| 處理完才推進游標 | 沒列出過、提問未回覆、承諾未兌現時 `events done` 提醒（stock-lab 的 `event_queue.py` 不查），`strict` 時拒絕；未回覆的提問與未兌現的承諾仍留在 `questions`、`commit list` |
| 名額分開發、等合併、等外部 | 等外部要有 HEAD 與期限；過期或有新 commit 就重新占名額 |
| 文件流程測試免 Issue、統籌可做小任務 | `triage` 第 2、3 類 |
| CI、審查、合併同一 HEAD | CI 與合併鎖目前的 HEAD：`merge-check` 印的命令帶 `--match-head-commit`；hook 核對證據、HEAD、時效與 session。審查照使用者指定和 stock-lab 一樣，可以沿用到只多了 update-branch 的 HEAD |
| 高風險獨審 | 沒有 `independent-review` label、或沒有涵蓋目前 HEAD 的統籌審查留言，不能合併；逐檔的「安全是因為…；證明：…」少了是提醒 |
| 主線紅不得結案 | `close` 核對 merge commit 與主線最新 CI |
| 本人直接授權 | `authorize grant` 只收互動終端機、照抄對象、限時、用一次；hook 擋代理執行 |
| 清理前確認存證 | `close` 先驗 `SHA256SUMS` 與被引用的檔，過了才刪或印容器清理命令 |
| 中斷先查落盤 | `recover`；事件文字也指向它 |
| 完整查詢才判定不存在 | 到查詢上限、留言滿一頁、快照過期都是「未查完」 |

## 沿用審查的例外

使用者指定規則和 stock-lab 一樣，優先於統籌先前「新 HEAD 一律複核」的要求。stock-lab 有明確的例外：

| stock-lab 原文位置 | 內容 |
| --- | --- |
| `docs/WORKFLOW.md:155`「合併」 | master 前進後以 `update-branch`（帶 `expected_head_sha`）併入 PR，「CI 重跑綠再合併」，沒有要求再審 |
| `docs/ops/WORKFLOW_REFERENCE.md:96`「複核」 | 只看 `<上次 head>..<新 head>` 的 first-parent 非 merge commit，「update-branch 帶進來的 master 不算」 |
| `docs/ops/COORDINATOR_REFERENCE.md:160`「只等合併」 | 最新審查可合併、必修 0 項，之後「只有 update-branch 的 merge commit（2 個 parent、committer 是 GitHub）」 |
| `tools/ops/slots.py` 的 `merge_only` | 上一列的程式；`tests/dev-workflow/compare_stock_lab.py` 拿它逐種比對 |

預設（`review.allow_base_merge_after_review: true`）：

- 沿用：審查的 HEAD 之後，每個 first-parent commit 都是兩個 parent、committer 是 GitHub、併進來的 commit 在 PR 的目標分支上。高風險檔的獨立審查同樣沿用。
- 仍要重審：多了一般 commit、在本機併主線、併了別的分支、GitHub 網頁上改檔、改寫過歷史。stock-lab 沒有放寬這些。
- 不受例外影響：必要檢查要在目前的 HEAD 上綠，合併命令鎖目前的 HEAD，證據同時記下目前的 HEAD 與審查的 HEAD。

設 `false`：HEAD 一變就要在新 HEAD 複核。

已知限制和 stock-lab 相同：committer 名稱可以在本機偽造；在 GitHub 網頁上解衝突的 merge commit 也是 GitHub 提交，程式分不出來，手冊要求重審。

## 只靠人守的規則

使用者要求規則和 stock-lab 的實際執行方式一樣。stock-lab 沒有程式擋的，預設與 `stock-lab` 範本都印「人工核對（不擋）」後照做；人工責任不變。`strict: true` 才全部改成拒絕。

判斷依據：先看 stock-lab 的腳本、hook、CI 會不會以非 0 結束，再看 `docs/GUARDRAILS.md` 的「強制手段」欄。

| 只提醒的項目 | stock-lab 來源 | 為什麼算只靠人 |
| --- | --- | --- |
| Issue 不是 open、欄位沒填、不是 3～5 條、依賴未完成 | `AGENTS.md:33`、`docs/templates/issue-task.md` | `dispatch.sh` 只讀本文判斷等待字樣 |
| 標題前綴 | `docs/WORKFLOW.md:20` | 沒有程式查 |
| 換別的說法寫的等待（「上線後 3 天」） | `docs/GUARDRAILS.md:197`「抓不到」 | `waiting_ac` 不認 |
| 任務檔的連結、AC 數、各節、沒填的欄位、白名單，以及放在 worktree 外 | `docs/templates/task-file.md` | `dispatch.sh` 只擋讀不到、空檔、目錄名的字元 |
| 檔案衝突 | `AGENTS.md:40`、`docs/WORKFLOW.md`「任務流程」3 | 沒有程式查 |
| 名額 | `docs/GUARDRAILS.md:192` | `patrol.sh` 只算給統籌看，不擋派工 |
| 安靜時段 | `docs/COORDINATOR.md:41` | `dispatch.sh` 不查時段 |
| 主線 CI 紅時派工 | `AGENTS.md:38` | `dispatch.sh` 不查 CI；合併與結案仍擋 |
| 同一張單的第二個 worktree、base 不在清單 | `docs/WORKFLOW.md`「任務流程」 | `dispatch.sh` 只擋同名 branch 與讀不到的 base |
| AC 只寫「通過」 | `docs/GUARDRAILS.md:15`「無（統籌 review…）」 | 規則 b 只查有沒有內容 |
| 高風險檔的「安全是因為…；證明：…」 | `docs/GUARDRAILS.md:18`「無」 | 沒有程式查；label 由規則 d 擋 |
| 留言類型、決定附提問連結、誰寫哪一種 | `docs/GUARDRAILS.md:182`「無」 | `comment.sh` 只做出站檢查 |
| 先留言、短訊只傳連結 | `docs/WORKFLOW.md:56` | hook 不查 terminal 的內容 |
| 承諾連到的留言、換手前補登記 | `docs/COORDINATOR.md:44` | `commit.sh`、`take_over.sh` 不查 |
| 事件沒處理完就標記 | `tools/ops/event_queue.py`（`done`） | 直接推進游標 |
| 結案時 Issue 還開著 | `tools/ops/close_task.sh` | 進整合分支時它自己關，不當成拒絕原因；這裡印命令 |
| 沒勾的 AC 用別的寫法 | `tools/ops/commitments.py`（`uncovered_ac`） | 只認 `- [ ] AC-<n>` |
| 第二次的錯誤還沒編成檢查、對照表沒更新 | `docs/GUARDRAILS.md:47`「無」 | `close_task.sh` 不查 |
| tag 的名稱格式、annotated、在主線上、主線最新 CI | `docs/RELEASE.md:11`；`docs/ops/WORKFLOW_REFERENCE.md:137`「不要求是 master 的祖先」 | `deploy.sh` 只看字元、遠端與那個 commit 自己的 CI |
| 登記重複或疑似的題目 | `docs/GUARDRAILS.md:76`「部分…沒跑不會被擋」 | `topic_index.py check` 的 exit 碼照舊，登記不擋 |
| 固定參數、輪次順序與上限、停手後開新輪 | `docs/spec/evidence.md:60`、`:539` | 登記是改文件與索引，沒有程式查 |
| 結論用字 | `docs/GUARDRAILS.md:77`「無」 | 試過逐句查，誤擋已核可的句子 |
| 探索性回測的四節 | `docs/spec/evidence.md:68` | 沒有程式查 |
| image 與 builder prune | `docs/WORKFLOW.md:59` | `agent_guard.cjs` 不擋 |
| 讀不到的留言本文（沒設 `outbound_patterns` 時） | `tools/ops/agent_guard.cjs` | 只有出站檢查啟用時才擋 |

PR 模板的其他欄位（`docs/GUARDRAILS.md:25`、`:45`）程式不查，照審查任務模板由人看。

## 保留的關卡

下面這些在 stock-lab 有一部分也只寫在文件或靠 GitHub 設定，但屬於授權、身分、CI、HEAD 或不可復原的動作，照任務要求不分模式一律拒絕：

| 關卡 | stock-lab 的情形 |
| --- | --- |
| 合併前要有統籌的審查留言，涵蓋目前 HEAD、必修 0 項 | 由統籌遵守（`docs/WORKFLOW.md`「Review 與合併」） |
| 高風險 PR 的 `independent-review` label | CI 規則 d |
| 必要檢查綠、落後要先更新 | GitHub 的主線規則 |
| 合併命令鎖 HEAD；hook 核對證據、時效與 session | 由統籌遵守 |
| 主線紅不合併其他 PR、不結案 | 合併由統籌遵守（`docs/WORKFLOW.md:156`）；結案由 `close_task.sh` 擋 |
| 本人在互動終端機授權付費、正式刪除、對外操作 | 由代理遵守 |
| 只有現任統籌能寫入、不能冒用統籌標記、退役後全部停止 | hook 擋退役的 session，其餘由代理遵守 |
| 刪資料、volume／system prune、改寫狀態檔、強推、動主線與 tag | hook 擋強推與刪資料；直接推主線、`gh api` 或 MCP 合併由代理遵守 |
| 審查、決定、承諾的作者要是擁有者、成員或協作者 | `coordinator_json.py` 對部分查詢用 `author_association` 過濾 |
| 沿用審查時重做一次合併比對內容 | 只看 commit 的兩個 parent 與 committer |
| `--extra-dir` 的名稱要帶單號 | 只擋保護目錄 |
| 部署前要有 `release check` 的證據、只回退到部署過的版本、備份先新後舊 | `deploy.sh` 與 `docs/RELEASE.md` |
| 驗證段只跑一次、代號不重用、機制要在同義詞表、探索性回測要有統籌決定 | `docs/spec/evidence.md`；重跑或亂登記補不回來 |
| 快照過期、留言或查詢不完整 | 完整查詢才判定「沒有」 |

## 和 stock-lab 不同的地方

| 項目 | 差異 |
| --- | --- |
| 寫入 GitHub | stock-lab 的腳本自己呼叫 `gh` 留言、關單、改看板；這裡只印命令，由代理執行 |
| 讀取 GitHub | stock-lab 的 monitor 常駐或由排程每分鐘跑一輪，`patrol.sh` 另查一次提問與名額。這裡只有 `events run` 與手動跑 `snapshot fetch` 才連網，只讀，用 `gh` 既有的登入；其他命令讀匯入後的快照 |
| 自動跑一輪 | stock-lab 的 monitor 常駐，由 `monitor_runner.sh` 安裝成 launchd agent，另有容器備援與看門狗。這裡一次只跑一輪，不常駐，也不安裝或啟用排程；手冊只給範例，使用者自己設 |
| 喚醒前的檢查 | stock-lab 先等 `tui-idle`，等不到就不送。這裡和手動送字一樣讀畫面：有確認框、讀不到、terminal 不在或輸入框有草稿就不送；統籌正在做事時照送，由代理的輸入佇列排隊 |
| 統籌在 Orca Chat | stock-lab 的喚醒只支援 terminal，這是這裡自己加的。看 `orca agent show` 的狀態，用 `orca agent send` 送，`orca agent wait` 查收下的回合；正在回合中就留到下一輪，不排隊；結果不明時先查上一次的 `requestId` 再決定要不要重送。欄位的意思以安裝的 Orca 1.4.323 實測與程式核對 |
| 送出後結果不明 | stock-lab 記成失敗，急件下一輪就重送。這裡只有 Orca 明確收下才算送出、明說沒寫進去才算沒送；其他先記「結果不明」，`monitor.wake_retry_minutes` 內不重送同一批，過了還沒處理才再送一次 |
| 一直叫不醒時 | stock-lab 在治理單留言。這裡不寫 GitHub，印在那一輪的輸出與排程日誌 |
| 一輪的鎖與時限 | stock-lab 用目錄鎖，看 pid 與心跳接手，自己的 Python 呼叫沒有時限。這裡用作業系統的檔案鎖，程序結束就放開；整輪另有總時限（Windows 沒有） |
| 有查詢失敗時 | stock-lab 各項分開處理：失敗的記 `failed` 或「未查完」，讀到的照用。這裡全部成功才換掉快照，有一個不成就整份不換 |
| 沒有網路時 | stock-lab 的 `patrol.sh --max-gh 0` 只印「未查完」，這兩支腳本都沒有匯入的選項。這裡保留 `snapshot commands` 與 `snapshot import` |
| 結案的 Issue、看板、容器、terminal | stock-lab 自動做；這裡印命令 |
| 主線還沒有任何 workflow 檔 | stock-lab 沒有這種情形；這裡對主線 CI 改成提醒，讓第一個加入 CI 的 PR 能過 `merge-check`，PR 自己的檢查與審查照舊 |
| `review.product_paths` 沒設 | stock-lab 一定有設；這裡把高風險以外的改動都當成產品，避免新專案漏設時程式被當成文件 |
| `.env` 的規則 | 和 `agent_guard.cjs` 相同的擋法；登入檔只認 Codex 與 Claude 設定目錄裡的，不擋專案自己的 `auth.json` |
| stock-lab 專屬的 hook 規則 | 沒有移植：heredoc 內文的反引號、`pr-assets` 分支、報價遮蔽、`smoke` 開頭的 compose project |
| 寫入權限 | stock-lab 沒有查。這裡 `preflight` 與 `doctor` 試寫流程要用的位置；`dispatch` 與 `close --apply` 寫不進去就先拒絕，不會做到一半 |
| 獨立審查的 session | stock-lab 的 `turn_hook.cjs` 只看 branch。這裡 `review-launch` 印的命令帶 `DEVFLOW_ROLE=reviewer`，不要求留言、不記成工程師；其他攔截照舊 |
| 已結案的單 | 結案成功又沒有 worktree 時，舊 session 的狀態不再成為事件 |
| 換手條件的壓縮次數 | stock-lab 以對話紀錄為準，讀不到才用 `PreCompact` hook 的計數，那個計數含子代理。這裡的 hook 用 `PostCompact`、不算子代理、以摘要的雜湊去重，和對話紀錄取大的；對話紀錄的 `compact_boundary` 以 `uuid` 去重 |
| 換手條件讀不到時 | stock-lab 記連續讀不到 context 的次數，3 次以上加印提醒。這裡每次都印原因並請統籌手動給，不記連續次數 |
| 換手空窗的留言 | stock-lab 由舊統籌以 `comment.sh` 留 `決定：`。這裡寫了標記就不能用統籌命令，改留不帶統籌標記的 `回報：換手空窗：`；它在治理單是急件事件，由新統籌寫成 `決定：` |
| 舊輸入框沒送出的文字 | stock-lab 查到它可能是介面的建議字（[8011593394](https://github.com/YiCheng0608/stock-lab/issues/1836#issuecomment-8011593394)）。這裡要先向使用者確認，才能當成交代 |
| 現況頁的資料 | stock-lab 的 `patrol.sh --overview` 當場以 GraphQL 查，留言超過 100 則再補一次。這裡離線，讀快照與本機狀態；留言滿一頁、快照過期都標「未查完」 |
| 現況頁的內容 | stock-lab 分索引、`--full` 與 `--overview <單號>` 三層，索引只留最後一則留言，另抓內文裡統籌要做的句子；內文的更正只在 `--overview <單號>` 那一層列出。這裡只有一層：每類留言最近一則的第一行與連結，加上等誰；不抓內文的句子，由動作前讀原文補 |
| 已關但 AC 沒收齊的單 | stock-lab 由 `take_over.sh` 查最近 48 小時關閉的單，不算 `NOT_PLANNED` 與 `DUPLICATE`。這裡由 `--closed` 讀已關的單（上限 1000 張），這兩種也列出並標關閉原因 |
| 留言的作者 | stock-lab 的現況頁以統籌標記分「統」「工」。這裡看 GitHub 的作者身分：外人與身分不明的都標出來，不當成決定 |
| 接回統籌 | stock-lab 的 `coordinator_agent.sh` 會先查退役清單與心跳。這裡由人先看 `coordinator status` |
| 規則對照表 | stock-lab 直接維護 `docs/GUARDRAILS.md`，沒有範本，也沒有程式查有沒有更新。這裡新增範本，`lesson prove` 在設了 `lessons.table` 而這次沒改到它時提醒；只看檔案有沒有改，不看內容。stock-lab 對照表的內容沒有搬 |
| 記錄第二次 | stock-lab 沒有記錄命令，先例只寫在 PR。這裡先 `lesson record` 先例、最後才記這次，結案時才會在這次的單提醒 |
| 沒有 Orca | stock-lab 一定有。`dispatch.backend` 是 `git` 時改印在哪裡啟動、貼上什麼，畫面由貼的人看 |
| 上一節的關卡 | 有幾項比 stock-lab 的程式多擋，因為是安全關卡 |

## 沒有移植

確定不做的：

| 項目 | 為什麼 |
| --- | --- |
| 常駐的 monitor 程式與它的安裝命令、容器備援、排程看門狗 | 工具不自己啟動或安裝排程；每一輪各自獨立，由使用者的排程觸發。看門狗與容器備援綁定 stock-lab 的服務 |
| 排程日誌的事件來源（daily、news） | 綁定 stock-lab 的排程與日誌格式 |
| 階段收尾的 DB 深度審查與頁面驗證工具 | 綁定 stock-lab 的資料與頁面；規則見 `delivery.md`「階段收尾驗證」 |
| 程式索引更新、CLI 版本檢查 | 綁定 stock-lab 主機上的工具 |
| 研究單結案通知、每週研究時數 | 綁定 stock-lab 的研究安排 |
| 盤中報價遮蔽 | 改用通用的 `outbound_patterns` |

還沒決定要不要做的在候選單，不算沒有移植：磁碟與暫存清掃（#13）、流程健檢與記憶檢查（#14）、關閉被重開的退役統籌分頁（#15）、主線 CI 範例（#16）、截圖上傳（#17）、維護模式（#18）、研究找題請求（#19）。
