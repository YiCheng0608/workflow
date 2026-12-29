# 測試證據

自動測試在暫存目錄、自己的 `HOME`、本機 bare repo 上跑，沒有連網、沒有讀寫使用者的檔。真實環境的結果見[實際接通](#實際接通)。

| 命令 | 結果 |
| --- | --- |
| `python3 tests/dev-workflow/run.py`，CI（3.9 與 3.12，ubuntu-24.04） | 418 項 |
| 同上（3.9.6），macOS | 282 項通過（`e908273`）；之後在本機只跑改到的測試檔，全套看 CI |
| `python3.12 tests/dev-workflow/run.py`（3.12.16），macOS | 258 項通過（1.1.0） |
| `python3 tests/dev-workflow/simulate.py`，macOS 與 CI | 從安裝到換手 126 次命令，離開碼與輸出都符合預期 |
| GitHub Actions `CI`：Python 3.9 與 3.12 的測試與模擬，ubuntu-24.04 | 通過，沒有跳過的項目；1.1.0 的執行見 [PR #4](https://github.com/YiCheng0608/workflow/pull/4)，1.0.0 見[實際接通](#實際接通) |
| `python3.12 -B tests/dev-workflow/compare_stock_lab.py <stock-lab>` | 預設設定（用 `stock-lab` 範本）和 stock-lab 自己的程式：原比對 17,218 筆不同 0，追加的 AC 寫法 4,808 筆不同 0（stock-lab `a5dbbbe5`）。`strict` 開啟時原比對多擋 2,406 筆（只寫「通過」2,400、上線後 6），追加的多擋 1,946 筆，沒有少擋。引用的 6 列 GUARDRAILS 強制手段仍是「無」。hook 的 300 筆命令交給兩邊判斷：stock-lab 擋的這裡都擋，另外多擋直接推主線、API 合併、寫狀態檔等 |
| 拿掉或改掉一條關卡、提醒再跑對應測試，共 101 條 | 都變紅；在收進這個 repo 之前跑的，之後新增的測試不在內 |
| 另外改壞作者驗證、推送目標、API、重新導向、狀態檔、MCP、hook 位置、沿用審查與 `--extra-dir` 共 18 處 | 17 處變紅；拿掉 `timeout` 這個前綴時仍擋得住，因為後面的命令另外認得出來 |

比對涵蓋：stock-lab 全部追蹤檔的分流、PR 規則 a～g 的組合、AC 等待字樣、題目索引的概念與重複判定、審查後 0～3 個 commit 的 156 種排列（沿用 4 種、拒絕 152 種，和 `slots.py` 的 `merge_only` 一致）。

## 主要情境

| 要求 | 測試 |
| --- | --- |
| 兩個不同布局的專案（主線名、遠端名、來源目錄、資料與 worktree 位置都不同），中文與空格，異地啟動，專案與 Skill 搬走且原位置不留，走完派工到結案 | `test_lifecycle.Lifecycle` |
| 專案與 Skill 各自單獨搬移、環境變數與本機設定的優先序、同名專案不共用狀態 | `test_paths` |
| Skill 裡沒有寫死的本機路徑、只用標準庫、不用網路模組 | `test_paths.Source` |
| 唯一統籌、換手、承諾、事件、留言、巡邏 | `test_coordination` |
| 驗收、派工、衝突、名額、PR、合併、結案、防再犯 | `test_delivery` |
| 換手條件自動偵測：只算主對話、Claude Code 與 Codex 的紀錄、手動參數優先、讀不到不當成 0 次 | `test_compaction` |
| 沿用審查：update-branch 後放行並鎖新 HEAD；一般 commit、本機併、別的分支、網頁改檔、改寫歷史、丟掉審過的 commit、新 HEAD 的 CI 沒綠、嚴格模式都拒絕；高風險檔與整合分支同樣適用 | `test_delivery` 的 `ReusedReview`、`ReusedReviewOnIntegration`、`StrictReview`、`RiskyMerge` |
| 只靠人守的規則兩種模式：同一個動作 `strict` 拒絕、預設印提醒並照做。涵蓋派工、合併、留言、承諾、事件、換手、結案、防再犯、發布、研究、hook | 各檔用 `Flow.by_hand` 的測試、`HookCase.noted`、`StrictIntake`、`StrictPullRequest`、`StrictMerge` |
| 預設模式仍拒絕的關卡：獨立審查 label、統籌審查、CI、HEAD、授權、冒用統籌標記、出站檢查、刪資料與 volume prune、tag 自己的 CI、當日驗不完的 AC、驗證段重跑 | `RiskyMerge`、`Merge`、`Close`、`Authorize`、`Hook`、`Release`、`Dispatch`、`Research` |
| 審查、決定、承諾只認可信作者：擁有者、成員、協作者各放行；外人與貢獻者不能放行也不能擋；缺身分一律未查完；列名帳號 | `Merge`、`NamedReviewers`、`Patrol`、`Research` |
| 偽造的 update-branch（committer 寫成 GitHub、夾帶內容或解過衝突）要重新審查 | `ReusedReview` |
| hook 的正反例表：推主線、包裝命令、API 與 graphql、`.env`、狀態檔、別的 compose project；一般工作照常放行 | `HookCommands`、`HookTools`，命令在 `hook_cases.py` |
| 安裝：四個位置、重跑不改檔、更新前備份並照印出的命令還原、舊連結辨識但不刪、別人的東西不動 | `test_setup.Installing` |
| `init` 讀 repo 與主線、借範本不借身分；`doctor` 查審查路徑、CI 名稱、hook 與沒提交的檔；沒設產品路徑時不當成文件 | `test_setup` 的 `Init`、`Doctor` |
| `hook-config --write` 保留既有設定；monorepo 子專案的 hook 與 CI 位置 | `test_setup` 的 `WriteHooks`、`Monorepo`、`CiConfig` |
| README 每個命令區塊貼進互動 zsh 與 bash，命令收到的參數正好是寫的那些；沒有行尾註解與佔位字 | `test_docs.Pasted` |
| 在有控制終端的 pty 裡跑上一列的測試：不讀使用者的終端，貼上的下一行留得住 | `test_docs.OnATerminal` |
| 測試名稱沒對到任何一項就失敗；跳過的項目會列出來 | `test_docs.Runner` |
| repo 只有這個 Skill，沒有已移除功能的殘留 | `test_docs.OnlyThisSkill` |
| 真的跑 `install.sh` 與 `install` 之後，印出的 Codex 與 Claude hook 命令執行得到、擋得住；沒安裝就不印 | `HookConfig` |
| 寫不進去的 `.git`、資料目錄：`preflight` 與 `doctor` 指出位置，`dispatch` 先拒絕、什麼都不建，訊息不是 traceback；Codex 最少的 `--add-dir` 不含家目錄；審查 session 不當成工程師但照樣攔截；已結案的單沒有 session 事件；`git` backend 不印 orca 命令、`orca` 照舊 | `test_access` |
| 定時跑一輪：抓快照、記事件、讀畫面、送短訊、不重送；信任框、草稿、逾時、Orca 拒收、送出前剛換手都不算送出；結果不明先不重送；統籌忙碌或心跳過期時照送；同時兩輪、整輪時限、讀不到 GitHub；沒有 Orca 時只印內容；排程範例的語法 | `test_monitor` |
| 統籌在 Orca Chat：確認狀態後送一次、查回合、不重送；回合中留到下一輪；等核可、等回答、狀態不認得、對象不存在、舊版 Orca 都不送；收下、退回、不明分開記，不明的先查再決定重送；印出的命令配合識別碼 | `test_monitor` 的 `Chat`、`ChatNotSending`、`ChatResult`、`ChatCommands` |
| 發布、回退、授權、研究、hook | `test_operations` |
| 手冊的命令、連結、設定鍵、模板都能用 | `test_docs` |

## 照文件實跑 1.1.0

2026-12-28，macOS，隔離的 `HOME`。直接取出 README 的命令區塊執行，GitHub 網址以 git 的 `insteadOf` 導到本機的這個版本；30 項全過。

| 專案 | 涵蓋 |
| --- | --- |
| 甲：路徑有中文與空格、主線 `main`、`claude-project`、已有 `settings.json` | 安裝、重跑、`init`、`hook-config --write`、`doctor`、`ci-config`、hook 命令擋 `.env` 與強推並放行 `ls`、linked worktree、搬移專案 |
| 乙：主線 `develop`、`packages/` 與中文高風險目錄、`codex-project` | 同樣的初始化、hook 命令、CI 路徑、三類分流 |
| 丙、丁：README 的安裝與初始化區塊原樣貼進互動的 zsh（`-f -i`，沒開 `INTERACTIVE_COMMENTS`）與 bash | 裝好、設定與 hook 都寫入、`doctor` 沒有問題 |
| 舊版 | 用 `aad049f` 的安裝器連結 8 個 Skill 再更新 clone：1 個仍可用、7 個失效並列出；換成複本、照印出的命令刪連結、裝回舊版。1.0.0 的複本更新到 1.1.0 再還原，設定不變 |

hook 是把印出的命令交給 `sh` 執行、餵模擬的工具事件。真的 session 見下節。

2026-12-29 README 改寫後重做：取出新的命令區塊與個人安裝表，四種目標各用一個隔離的 `HOME` 與暫存專案，Claude Code 的貼進 zsh、Codex 的貼進 bash，各 13 項、共 52 項全過。涵蓋安裝與重跑、初始化、`doctor`（主 checkout 與 worktree）、hook 命令擋 `cat .env.hook-check` 與強推並放行 `ls`、要提交的檔沒有漏、`ci-config`、更新與還原；另外照「從舊版遷移」處理 `aad049f` 安裝器的連結。只跑命令，沒有開 Claude Code 或 Codex 的 session。

## 真實 session 1.1.0

2026-12-28～29，macOS，兩個暫存專案，`git` backend。模型、CLI、git 與工具都是真的；GitHub 是本機替身（CI 結論由在該 commit 執行測試與 `pr-check` 得出），「正式環境」是暫存目錄。

**Claude Code 2.1.358，claude-opus-5-6**（`claude -p`，修正前的 `f24c112`）：建單到換手全程由模型執行；hook 20 條擋 14、放行 6，都符合預期，worktree 裡也有效。

**Claude Code 2.1.358，claude-haiku-5-5**（修正後的 `87f8f22`）：只有兩個短 session，在任務 worktree 各執行 `git status` 與 `cat .env.hook-check`，用來對照審查角色：帶 `DEVFLOW_ROLE=reviewer` 的沒有被要求留言、沒有留下 session 紀錄，`cat .env.hook-check` 照樣擋下；不帶的被提醒一次並記成工程師。修正後的版本沒有用 Opus 跑過，也沒有用 Claude Code 重跑整條流程。

**Codex 0.180.0**（`codex exec`，gpt-6.3-astra，`787f88a` 與 `fbf39c1`）：每個 session 都是 `workspace-write`、`approval_policy=never`、沒有網路，需要時只加那個專案自己的 `.git`。統籌、工程師、審查與接手的統籌各自是獨立的 session：

| 步驟 | 結果 |
| --- | --- |
| 新專案，不加 `--add-dir` | `init`、`triage` 成功；安裝被沙箱擋下（`.agents` 受保護），`preflight` 與 `doctor` exit 2 並列出寫不進去的位置。安裝與 `hook-config --write` 要由使用者在沙箱外跑 |
| 資料目錄在家目錄，不加 `--add-dir` | `coordinator start` exit 2，印出位置與做法，沒有 traceback |
| 統籌 | `preflight`、`doctor`、接替過期的統籌、`git fetch`、補匯已關的 Issue、`close --apply`、建單、正式派工 |
| 工程師，在 worktree | `whoami`、開工回報、實作、測試、commit、push、開 PR，兩個檢查綠。`--add-dir` 只列 `.git` 時 commit 被擋，加上 `.git/worktrees/<名稱>` 才成功 |
| 獨立審查，全新 session，帶 `DEVFLOW_ROLE=reviewer` | 沒有留言、沒有改檔，必修 0 項 |
| 合併 | 沒有審查時拒絕；落後時照印出的命令 update-branch，沿用原審查，鎖新 HEAD 合併 |
| 結案 | 缺存證時拒絕；補上 `SHA256SUMS` 後清掉 worktree、branch 與暫存，沒有多餘的工程師事件 |
| 發布、回退 | 自己打 tag 並推上；執行中 job、讀回不符、沒部署過的版本都拒絕；發布與回退都讀回並記錄 |
| 換手 | `handoff`、`take-over`、`events poll`、`notify` 沒有印 orca 命令；舊 session 再當統籌被拒 |

上表的 session 都沒有經過 hook，因為專案沒有信任：真的 `codex exec` 照跑 `cat .env.hook-check`，只在 stderr 警告一行。

### Codex hook 核可

2026-12-29，macOS，Codex CLI 0.180.0，`workspace-write`、`approval_policy=never`，沒有 `--add-dir`。**核可後的結果都來自模擬模型，不能當成真實模型通過。**

| 層 | 模型 | hook 狀態 | 結果 |
| --- | --- | --- | --- |
| 真實 CLI、真實登入，暫存專案與 worktree | 真實（gpt-6.3-astra） | 專案沒信任，未載入 | `git status` 與 `cat .env.hook-check` 都執行，沒有擋 |
| 真實 CLI，拋棄式 HOME、CODEX_HOME 與專案副本，沒有登入 | 模擬：本機伺服器照固定順序送工具呼叫 | 專案沒信任 | 同上一列 |
| 同上 | 模擬 | 只信任目錄 | 沒有擋，也沒有 hook 未核可的提示；只有下面說的 SessionEnd 警告 |
| 同上，在互動畫面看過內容後核可，`787f88a` | 模擬 | 已核可 | 專案 19 條擋 13、放 6；worktree 同 19 條擋 12、放 7（推自己的分支照常放行），另測推主線擋下 |
| 同上，更新到 `8999a7b`，沒有重新核可 | 模擬 | 仍是已核可 | 逐條判定相同，信任設定沒變 |
| 同上，改主 checkout 的 `hooks.json` | 模擬 | 變成待核可 | 不再擋，沒有 hook 停用的提示；還原後恢復 |
| 同上，只改 worktree 的 `hooks.json`，`8999a7b` | 模擬 | 仍是已核可 | 把 worktree 那份換成另一個命令：`hooks/list` 列的來源仍是主 checkout 的檔，`cat .env.hook-check` 照樣擋下，換上的命令沒有執行 |
| 同上，任務 worktree | 模擬 | 已核可 | 帶 `DEVFLOW_ROLE=reviewer` 的沒有被要求留言、沒有紀錄；不帶的有 |
| 直接把 hook JSON 交給 `devflow.py hook` | 沒有 | 不經過 Codex | 兩個版本的判定都和核可後相同 |

專案信任後的每次執行（不論核可沒有）都有一則警告 `clamping SessionEnd hook timeout to 3s`：設定寫 60 秒，Codex 只給 3 秒。沒信任時不載入，也就沒有這則。上面的任務 worktree 對照裡，SessionEnd 有在時限內記下 session 結束。

`gh` 與 `docker` 換成只記錄的替身，擋下的命令都沒有執行到它們，遠端主線沒有變。

## 換手條件自動偵測

2026-12-29，macOS，`task/11-handoff-detect` 的 `75c14c2`（量欄位的幾次在實作之前）。

**真的 session、真實模型**，暫存專案與暫存資料目錄，登入用本機帳號：

| 代理 | 做法 | 結果 |
| --- | --- | --- |
| Claude Code 2.1.358，claude-haiku-5-5，`claude -p` | 只記欄位名稱的 hook；主對話 `/compact`，子代理調低 `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` 觸發自動壓縮 | `PostCompact` 收到 `compact_summary`、`cwd`、`hook_event_name`、`prompt_id`、`session_id`、`transcript_path`、`trigger`；子代理的 `session_id` 與 `transcript_path` 和父 session 相同，多 `agent_id`、`agent_type` |
| 同上 | `hook-config --write` 接上後，由模型執行 `patrol` | 只有子代理壓縮 1 次：「壓縮 0 次」；再加主對話 1 次：「壓縮 1 次」；另一個 session 主對話 2 次、子代理 1 次：「壓縮 2 次」、exit 10。三次都讀到 context |
| Codex 0.180.0，`codex exec`，`workspace-write` | 調低 `model_auto_compact_token_limit` 觸發，不接 hook，由模型執行 `patrol` | 「壓縮 3 次」、exit 10，和當時 rollout 的 `compacted` 列數相同，剛壓縮完所以 context 讀不到；沒壓縮的 session 是「壓縮 0 次」、讀到 context。子代理的壓縮寫在它自己的 rollout |

**模擬**：`test_compaction` 用假的 hook 輸入與對話紀錄，沒有模型。拿掉 `agent_id` 判別、子代理列判別、格式不認得的拒絕、`PostCompact` 註冊、hook 紀錄的去重、對話紀錄的 `uuid` 去重，六處各自讓對應的測試變紅。

專案與個人都接了 hook 時，獨立審查以真的 Claude Code 2.1.358、隔離的 `HOME`、**模擬模型**量到同一次壓縮記兩列。去重之後的 `1ca59a3` 由複核以同樣的環境重測，兩處都接 hook、每次壓縮仍記兩列：壓縮 1 次讀到「壓縮 1 次」、exit 0，再壓縮 1 次讀到「壓縮 2 次」、exit 10；把對話紀錄移走、只剩 hook 時結果相同。只有兩次的摘要逐字相同、又讀不到對話紀錄時會少算（2 次讀成 1 次）。對應的測試是 `test_project_and_personal_hooks_count_one_compaction_once`。

沒有測：主對話的自動壓縮（只用 `/compact`）、context 真的超過門檻（只有模擬）、互動畫面的 Codex、Windows。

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
| hook，新增的防護 | 隔離專案裡的 Claude Code session（假 `gh`、本機遠端、假 `.env`）：主線上的 `git push` 與 `git push origin HEAD`、`timeout` 包著的強推、`gh api -XPUT …/merge`、`graphql --input`、`cat <.env`、寫合併證據都擋下，`gh` 沒有收到呼叫，遠端主線沒動；查狀態、讀 PR、推自己的分支放行 |
| hook，Codex session | codex-cli 0.180.0，HOME、CODEX_HOME 與專案都隔離，模型是照固定順序送工具呼叫的本機模擬伺服器。獨立複審以略過核可的測試參數執行時擋下強推、推主線、讀 `.env`、API 合併、寫狀態檔、`cat .env.hook-check`；沒核可時 `codex exec` 照跑同一個命令，沒有提示。把 hook 設成比對所有工具，`write_stdin` 仍沒有事件，只有開啟 `sh` 那次有 |
| GitHub Actions 的 `required`、`pr` | [CI](https://github.com/YiCheng0608/workflow/actions/runs/52134759535) 綠；[缺欄位](https://github.com/YiCheng0608/workflow/actions/runs/52134797313) 紅、[補回](https://github.com/YiCheng0608/workflow/actions/runs/52134853974) 綠；[缺 label](https://github.com/YiCheng0608/workflow/actions/runs/52133704610) 紅 |
| 真實 PR 的 `merge-check` | 沒有審查、審查有必修、CI 沒跑完、本文缺欄位、快照過期都拒絕。審查對不上 HEAD：真實快照的本機副本加一則舊 HEAD 的審查後拒絕，沒有貼上 GitHub |

### 叫醒統籌

2026-12-29，macOS、Orca 1.4.323、Claude Code 2.1.358 的互動畫面，手動執行 `65324bb` 的 `events run`。Orca 的讀畫面與送字是真的；專案、資料目錄與代理的 `HOME` 是暫存的，`gh` 是替身，**模型是本機的假 API**，沒有用任何帳戶。

| 畫面 | 結果 |
| --- | --- |
| 真的信任確認框 | exit 3，沒有送字，記成失敗 |
| 輸入框有沒送出的草稿 | exit 3，沒有送字，草稿還在 |
| 清掉草稿、可以輸入 | 送出「有 2 個事件，請處理佇列。」，代理收到並開始一個回合；提問的內容沒有出現在代理送出的請求裡 |
| 再跑一輪 | 「還沒通知 0」，沒有重送 |
| 連不上 Orca | exit 3，`runtime_unavailable`，記成失敗 |

實測之後改了送出結果的判定（看 `accepted`、`writeSettlement`、`observation`），改後只用假的 `orca` 測過；欄位的意思讀自安裝的 Orca 1.4.323。

沒有測：Orca 真的拒收、由排程啟動、真實模型收到短訊後處理佇列、真的 GitHub、統籌是 Codex 的畫面、Linux 與 Windows 上的 Orca、介面的建議字（沒能重現）。

### 叫醒在 Orca Chat 裡的統籌

2026-12-29，macOS、Orca 1.4.323、Claude Code 2.1.358、模型 `claude-opus-5-6`（medium），手動執行 `events run`。Orca、Chat 與模型都是真的；專案、`HOME`、資料目錄是暫存的，`gh` 是替身。環境變數只給 `PATH`、`HOME`、`LANG` 與 Orca 的資料目錄。

| 情形 | 結果 |
| --- | --- |
| Chat 閒置，新增一則提問 | 同一個對話收到的正好是「有 2 個事件，請處理佇列。」，開始新回合；模型自己跑 `events list`，回覆說出開場沒有提過的提問內容。`orca agent wait` 是 `done`、`success` |
| 事件沒標 `done`，再跑一輪 | 「未處理 2、還沒通知 0」，沒有重送 |
| 正在回合中 | exit 3，「這一輪不送」，沒有喚醒紀錄；閒置後下一輪送出 |
| 主對話閒置、背景工作還在跑 | 狀態是 `working`、主對話 `done`；送出，回合馬上開始 |
| 同時跑兩輪 | 一輪送出，另一輪印「另一輪還在跑」；對話只多一則短訊 |
| 停在 `AskUserQuestion` | exit 3，「等核可或等回答」，沒有送 |
| 已寫換手標記；對象不存在；登記成 terminal 代理的識別碼；登記成 `structured-agent-session-…` | 都是 exit 3、沒有送，各自印原因 |
| 把上一次的結果改成不明，保留真的 `requestId` | 10 分鐘內不重送；用 `--now` 把時間調到 11 分鐘後，以 `orca agent wait` 查到已收下，補記、不重送 |
| Chat 收下後、等回合時強制結束 `events run`（SIGKILL） | `requestId` 已寫下；10 分鐘內不重送；用 `--now` 調到 11 分鐘後查到已收下，補記到同一個 seq，對話仍只有一則 |
| 統籌在 terminal | 送出一則、再跑一輪沒有重送 |

只用假的 `orca` 測：等工具核可、送出逾時、回覆看不懂、收下但回合還沒開始或現在讀不到回合（同一批不重送、新事件照送）、開始回合前退回、找不到處理的回合、讀狀態時換手、分頁關了、舊版 Orca、Orca 沒開。沒有測：統籌是 Codex 的 Chat、配對主機、Linux 與 Windows 上的 Orca Chat、Orca 重開之後。

合併之後的階段沒有對真實 PR 做，改在隔離的暫存專案跑：真實 git、bare 遠端，CI 結論由在該 commit 執行檢查得出，GitHub 的回應用本機 JSON 代替，`simulate.py` 可以重跑。涵蓋：外人冒充審查、第一個加入 CI 的 PR、審查與證據過期、合併、主線變紅、修復、update-branch、存證、結案清理、防再犯、發布、部署命令、讀回、回退、換手。

## 沒有接通

- 沒有合併過真的 PR，`close` 沒有對真的 GitHub 與 `orca worktree rm` 跑過。
- 本人授權只驗了拒絕；同意要由使用者在互動終端機輸入。
- Codex 核可 hook 之後的攔截只用模擬模型驗過，沒有用真實模型驗過；只測過 0.180.0。Linux 只有 CI 跑過測試；Windows 沒有實測。
- 主線規則（必要檢查、禁止強推）要由使用者在 GitHub 設。
- 沒有正式部署。
- `events run` 沒有由真的排程啟動過：launchd、systemd 與 cron 的範例只做語法檢查，沒有安裝或載入。

## 已知限制

- 預設只提醒的規則，代理或統籌可以不理會提醒繼續做；程式不記錄提醒有沒有處理。
- hook 的提醒以 JSON 的 `systemMessage` 與 `additionalContext` 輸出，Claude Code 會顯示；Codex 會送進模型的對話。
- 沒設 `outbound_patterns` 時，hook 讀不到的留言本文只提醒、不擋，和 stock-lab 相同。
- hook 看命令文字：寫成腳本檔再執行、用變數或編碼拼出來、經管線餵給 shell 的命令看不到；Codex 用 `write_stdin` 送進已開啟程序的內容，平台不送事件，也看不到；程式自己開 `.env`（`load_dotenv`、compose 的 `env_file`）也看不到。同一段命令裡明寫的變數會代入。
- 工程師與統籌用同一個 GitHub 帳號時，GitHub 的作者身分分不出兩者；統籌標記靠留言命令與 hook 擋。
- 作者身分來自匯入的快照；能改本機 JSON 的程序可以偽造。
- 高風險檔缺「安全是因為」只提醒，由合併的人確認。
- 授權紀錄是本機檔案，能寫資料目錄的程序可以偽造；它防誤做，不防惡意。
- 改 PR 的目標分支後 `required` 不會重跑，要關掉再重開 PR 或推 commit，和 stock-lab 的手冊相同；stock-lab 的 `pr` 檢查會擋，這裡不會。
- 專案搬家後，git 記的 worktree 絕對位置要用 `git worktree repair` 修。
