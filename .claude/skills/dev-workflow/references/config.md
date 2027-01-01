# 設定

專案只寫和預設不同的鍵；預設在 [workflow.default.json](../assets/workflow.default.json)。不認得的鍵、型別不對都會拒絕。設定的意思只寫在這一處，其他文件放連結（[文件原則](delivery.md#文件原則)）。

| 鍵 | 用途 |
| --- | --- |
| `github_repo`、`project_number`、`governance_issue` | `owner/name`、看板號（0 是不用）、使用者決定的治理單（0 是不用；`D init` 寫 0） |
| `base_branch`、`remote`、`integration_branches` | 主線、遠端、長期整合分支 |
| `strict` | 只靠人守的規則要不要自動拒絕。預設 `false`：印「人工核對（不擋）」後照做。`true` 全部改成拒絕，見[自動拒絕與人工核對](delivery.md#自動拒絕與人工核對) |
| `slots` | 同時開發的任務數，預設 3 |
| `snapshot_max_age_minutes` | 快照、合併與部署證據的有效分鐘 |
| `timezone` | IANA 名稱或 `+08:00` |
| `coordinator_mark` | 統籌留言最後一行的標記 |

## paths

| 鍵 | 用途 |
| --- | --- |
| `data_dir`（或 `data_dir_name`） | 狀態與紀錄，在 repo 外 |
| `task_dir` | 任務暫存 `t<issue>` 的上層，預設家目錄；代理在沙箱裡跑時設成專用目錄 |
| `worktree_dir` | `git` backend 建 worktree 的位置 |
| `evidence_dir` | 存證，預設 `<data_dir>/evidence` |
| `official_data`、`backup_dir`、`release_dir` | 正式資料、備份、發佈 checkout；結案與 hook 都不准刪 |
| `research_index` | 題目索引，在 repo 裡 |
| `templates_dir` | 專案自己的模板；`doctor` 的 `templates` 是目前用的 |

## 代理與派工

| 鍵 | 用途 |
| --- | --- |
| `agents.<供應者>.<coordinator、engineer、review>` | 模型與強度；`model` 空字串是用該 CLI 的預設 |
| `agents.<供應者>.launch`、`coordinator_launch` | 啟動命令，`{model}`、`{effort}`、`{settings}`、`{task_dir}`、`{worktree}` 會代入 |
| `dispatch.provider`、`dispatch.backend` | 用哪個供應者；`orca` 印 orca 命令，`git` 印在哪裡啟動、貼上什麼 |
| `dispatch.host_min_gb`、`remote_must_be_fresh_minutes`、`launch_env` | 磁碟下限、多久內要 fetch 過、工程師的環境變數 |
| `coordinator.*` | 心跳、換手門檻 |
| `monitor.batch_minutes`、`wake_retry_minutes`、`stale_minutes` | 不急的事件最久等幾分鐘才喚醒；沒送成或結果不明時隔幾分鐘再送（送進 Chat 而有 `requestId` 的先查那一次，沒收下才再送；急件沒送成時每一輪都再看一次畫面）；事件放幾分鐘沒有統籌處理就請使用者開統籌 |
| `monitor.engineer_waiting_minutes`、`prompt_blocked_minutes` | 工程師回合結束沒留言、停在確認框，各過幾分鐘成為事件 |
| `monitor.round_seconds` | `D events run` 一輪的總時限，預設 180、至少 90；其中 75 秒留給讀畫面或 Chat 狀態、送字與記錄，其餘給抓快照（最多 120） |

## 審查

`review.high_risk_paths`、`product_paths`、`screenshot_paths`：從 Git repo 根目錄寫（和 `git diff` 印的一樣，monorepo 的子專案也是）；`/` 結尾是整個目錄；含 `*` 只在同一層比，沒有 `/` 時比檔名；`!` 開頭是排除。會放寬關卡的檔（`.devflow/workflow.json`、hook 設定 `.claude/settings.json` 與 `.codex/hooks.json`、CI、部署與遷移、排程；Skill 裝在專案裡時還有它的 `scripts/` 與 `assets/`）應列進高風險，`D init` 會先列好專案裡有的。

`product_paths` 是空的時分不出產品與文件，`D triage` 與 `D pr-check` 把高風險以外的改動都當成產品。真的沒有產品程式或高風險路徑，明寫 `["!*"]`。

| 鍵 | 用途 |
| --- | --- |
| `required_checks`、`base_ci_workflow` | PR 必要檢查的名稱（job 的 `name`，沒有就是 job id；matrix 是 `test (3.12)` 這種）、主線 push 時跑的 workflow 的 `name`。對不上時 `merge-check` 會一直拒絕 |
| `independent_review_label` | 高風險 PR 的 label |
| `big_pr_lines`、`big_pr_tokens`、`diff_exclude` | 大 PR 門檻與不計的檔 |
| `outbound_patterns` | 不能送上 GitHub 的內容（正規表示式），留言、PR 與 hook 都查；有設時，hook 讀不到本文的命令也擋 |
| `trusted_logins` | 留言能替專案說話的 GitHub 帳號。空的時看 GitHub 的身分：repo 擁有者、組織成員、協作者都算；組織成員多、不是人人能合併時要列名 |
| `stale_memory_field` | PR 是否必填「會過期的記憶」 |
| `allow_base_merge_after_review` | 審查後只有 GitHub update-branch 併入目標分支時沿用原審查；預設 `true`。`false`：HEAD 一變就要在新 HEAD 複核；和 `strict` 各自獨立 |
| `lessons.table` | 規則對照表的檔；設了之後 `lesson prove` 提醒同一個改動要更新它。還沒有表時複製[範本](../assets/templates/guardrails.md) |

## 發布、授權、環境

| 鍵 | 用途 |
| --- | --- |
| `release.tag_pattern` | 發佈 tag 的格式，不符時提醒 |
| `release.*_command` | 部署、回退、備份、讀回、讀 schema、清舊版；`{tag}`、`{commit}` 會代入；只印出來 |
| `release.blocking_jobs` | 在跑時不能部署的 job |
| `release.forbidden_windows`、`forbidden_weekdays_only` | 不能部署的時段，頭尾都算 |
| `release.needs_user_approval` | 每次部署都要本人授權 |
| `authorization.actions`、`valid_minutes` | 要本人授權的動作與有效時間 |
| `environment.dispatch_quiet_windows`、`commitment_avoid_windows` | 不派新工、承諾不排進去的時段 |
| `environment.weekday_only_words` | 承諾提到這些字就不排在週末 |
| `environment.exclusive_resources` | 不能同時用的資源：`{"db": {"label": "…", "conflicts": ["…"]}}` |
| `environment.test_project_prefixes` | 任務的 compose project 前綴，後面接數字 |

## 研究與文案

`research.*`：開關、label、同時張數、清單單、停手輪數、每輪上限、門檻（`base_alpha`、`correction_after`、`base_t`）、最少天數、同義詞 `synonyms`（概念 → 說法；概念名稱本身也要列進說法才會比）、影響「沒有可開的項目」的輸入檔 `inputs`、結論不能用的說法 `strong_words`。重開條件逐題寫在索引的 `reopen`。

`text.*`：留言前綴、標題、Issue 與 PR 的欄位名稱、等待字樣、terminal 短訊、確認框字樣。`wait_patterns`、`wait_next_patterns` 是會擋派工的等待字樣；`strict_wait_patterns`、`strict_wait_next_patterns` 是較寬的一組，預設只用來提醒，`strict` 開啟才擋；`wait_reason_blank` 是模板裡沒填的等待理由。`board_todo`、`board_doing`、`board_merging`、`board_done` 是看板的狀態名稱，要和看板上的選項一樣；`project_number` 是 0 時不用，誰在什麼時候設「待整合」見[開 PR](delivery.md#開-pr)。`wake_notice` 只能用 `{count}` 這個佔位符，有別的時不送也不記喚醒，exit 2。換語言時和 `templates_dir` 一起改；命令列訊息與 `AC-<n>` 編號固定。
