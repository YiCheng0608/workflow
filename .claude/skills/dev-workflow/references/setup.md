# 安裝與設定

需要 Python 3.9 以上與 git；不必裝套件。安裝用[來源 repo](https://github.com/YiCheng0608/workflow) 的 `install.sh`，位置、更新、還原與移除見它的 [README](https://github.com/YiCheng0608/workflow#readme)。這裡從裝好之後開始。

1. `D init --product <產品目錄/> --high-risk <高風險目錄/>`：建 `.devflow/workflow.json`。路徑選項可重複，從 Git repo 根目錄寫。
   - 從 Git 讀 `github_repo`、`base_branch`、`remote`，印出來的要核對；看不出來時用 `--github-repo`、`--base-branch`。
   - 派工的代理是 Codex 時加 `--provider codex`。沒有 `orca` 就用 `git` backend，可用 `--backend` 指定。
   - 環境和 stock-lab 相近時加 `--profile stock-lab`：只借規則，專案名稱、repo、看板與治理單不帶過來。
   - monorepo 的子專案第一次要指明：`D --project <子目錄> init`；不指明會建在 repo 根目錄。
   - 已有設定就不改。
2. 高風險路徑只會自動列 CI、設定、hook 與專案裡的 Skill。專案的遷移、部署、排程、金流、權限要補上。各鍵見 [config](config.md)。
3. `D hook-config --provider <claude 或 codex> --scope <project 或 user> --write`：併進既有設定，只換自己的項目，改之前先備份；看不懂的設定檔不動。不加 `--write` 只印出來。`--scope` 照 Skill 裝在哪裡選，那裡沒有 Skill 時拒絕，因為 hook 找不到腳本會讓代理的每個工具都被擋。

   | scope | 寫到 | 範圍 |
   | --- | --- | --- |
   | `project` | `.claude/settings.json`、`.codex/hooks.json` | 要提交。Claude Code：主 checkout 與每個 worktree 都要同時有設定檔和 Skill。Codex：worktree 用主 checkout 的 `hooks.json`，每個 worktree 仍要有 Skill。缺設定檔，那裡沒有防護；缺 Skill，那裡的工具全部被擋 |
   | `user` | `~/.claude/settings.json`、`~/.codex/hooks.json` | 這個使用者的每個專案；沒有 `.devflow/workflow.json` 的專案放行 |

   設定放好不等於生效，開新的 session 驗一次：
   - Codex 的 hook 要使用者先信任專案、再核可 hook，見下面的[Codex 的 hook 核可](#codex-的-hook-核可)。先核可，再用 `codex exec`。
   - 請代理執行 `cat .env.hook-check`。這個檔不存在，沒生效也不會有影響：看到「dev-workflow 擋下」是生效，看到找不到檔案是沒生效。每一種用法（互動、`exec`、worktree）各驗一次。
4. CI：專案的測試要在 PR 與主線 push 都跑，把實際名稱填進 `review.required_checks` 與 `review.base_ci_workflow`。`D ci-config --write` 把檢查 PR 內容的 workflow 寫到 `.github/workflows/pr.yml`，已有不同內容時拒絕，不加 `--write` 只印出來；Skill 要裝在專案裡並已提交，個人安裝的那份 CI 讀不到。不用它就把 `pr` 從 `required_checks` 拿掉。高風險 PR 要用的 label 先建好：`gh label create independent-review`。
5. `D doctor`：`problems` 是空的（exit 0）才算好；`warnings` 逐項看過；`treated_as_docs` 是目前會當成文件、不要求 Issue 的位置，不該有程式目錄。它看設定與檔案，看不到 Codex 核可了沒，也不會連到 GitHub 核對檢查名稱。
   用 Codex 時再照下面的[Codex 的沙箱](#codex-的沙箱)決定要開放哪些位置。
6. 用 PR 把 `.devflow/`、專案裡的 Skill 與 hook 設定合併進主線，再派工。
7. GitHub 的主線規則：要求 `review.required_checks`、只收 merge commit、禁止強推。這是對外操作，由使用者決定。主線還沒有任何 workflow 檔時，`merge-check` 對主線 CI 只提醒，PR 自己的必要檢查與審查照舊；這時先跑一次完整的 `git fetch`，再跑 `D snapshot fetch`：它照樣查每個長期分支的 CI，只有 `gh` 回報找不到 workflow、本機剛 fetch 的那個分支也沒有 workflow 檔時，才當成那個分支還沒有 CI，`runs` 標「未查完」；其他失敗一律不換快照。手動匯入時 `gh run list` 會失敗，那個分支不給 `--runs`。

## 更新 GitHub 快照

| 命令 | 連網 | 做什麼 |
| --- | --- | --- |
| `D snapshot fetch` | 會 | 同時跑 `D snapshot commands` 列的每個唯讀 `gh` 查詢並匯入；用 `gh` 既有的登入，不寫入 GitHub，不讀也不存權杖 |
| `D events run` | 會 | 跑完一輪：先做和 `D snapshot fetch` 一樣的事，再記事件、需要時叫醒統籌，見[定時跑一輪](platforms.md#定時跑一輪) |
| `D snapshot commands` | 不會 | 印出那份 `gh` 命令 |
| `D snapshot import …` | 不會 | 匯入那些命令的輸出檔 |

- 有網路時用 `D snapshot fetch`。先用 `gh auth status` 確認已登入；有設看板時，登入要有讀 Projects 的權限。
- 任何一個查詢失敗、沒登入、輸出不是 JSON，或整批超過 `--timeout`（預設 120 秒）：exit 2、印原因，原有的快照不變。
- 印「鎖一直被占用」時，多半是前一個 `D snapshot fetch` 被強制結束；最多 60 秒後自動收回，稍後再跑一次，不用自己刪。
- 筆數到查詢上限時照常匯入，標「未查完」。
- 開始抓之後，別的命令已寫入更新的快照時，保留較新的那份並印出說明（exit 0）。
- 快照整份換新，之前用 `--add` 補的單張要重新補。
- 沒有網路時：在有網路的地方跑 `D snapshot commands` 印的每個命令，各存成檔，再用 `D snapshot import` 匯入：清單依序給 `--issues`、`--prs`、`--merged`、`--runs`、`--board`，`gh issue view` 的輸出給 `--thread`。

## Codex 的 hook 核可

以下行為在 Codex CLI 0.180.0（macOS）實測；真實模型只驗過「專案沒信任」，其餘狀態用模擬模型驗。其他版本先照最後的無害驗證確認，不要假設相同。

信任目錄與核可 hook 是兩個步驟，都由使用者本人在互動畫面做。代理不能代為核可，也不要用略過信任或核可的參數。

| 狀態 | hook | `codex exec` 有沒有提示 hook 沒生效 |
| --- | --- | --- |
| 專案沒信任 | 不載入，不擋 | stderr 一行 `Untrusted project-local configuration is disabled` |
| 只信任目錄，hook 沒核可 | 不執行，不擋 | 沒有 |
| 核可後，主 checkout 的 `.codex/hooks.json` 又改過 | 改到的 hook 不執行，不擋 | 沒有 |
| 已核可，設定沒變 | 執行 | 不需要 |

- 在主 checkout 核可一次就好：linked worktree 載入的是主 checkout 的 `.codex/hooks.json`，信任與核可也共用，只改 worktree 自己那份沒有作用。命令從所在的 checkout 找腳本，所以每個 worktree 都要有 Skill。
- 核可對應 `hooks.json` 的內容，不對應 `devflow.py`。更新 Skill 而 `hooks.json` 沒變時不用重新核可；腳本被改動，Codex 也不會提醒，所以 Skill 的 `scripts/` 要列在 `review.high_risk_paths`。
- `hooks.json` 變動後，在互動畫面用 `/hooks` 看過再核可，並重驗。
- 專案信任後，每次執行都會警告 `clamping SessionEnd hook timeout to 3s`：Codex 把 SessionEnd 的上限從 60 秒縮成 3 秒。它和核可無關，有沒有核可都會出現，不能當成 hook 生效或沒生效的依據。
- 無害驗證：請代理執行 `cat .env.hook-check`，主 checkout 與 worktree 各一次。核可後、`hooks.json` 變動後、換 Codex 版本後都要做。沒有錯誤或警告不代表 hook 有效，只有看到「dev-workflow 擋下」才算。

## Codex 的沙箱

`workspace-write` 只能寫目前的 checkout 與暫存目錄：`.git`、家目錄都寫不進去，也沒有網路。`commit`、`git fetch`、派工、結案，以及放在家目錄的資料目錄與任務暫存都會失敗。

1. 在要跑 Codex 的那個 checkout 執行 `D preflight`（工程師加 `--role engineer --issue <號>`）。它試寫每個位置再刪掉試寫的檔，列出用途，印出最少的 `--add-dir`。有寫不進去的是 exit 2。它不改任何設定。
2. 由使用者決定要不要照印的參數開啟。只加在那一次的命令，不寫進 `config.toml`，也不要用 `--dangerously-bypass-approvals-and-sandbox`。
   - worktree 要同時列主 checkout 的 `.git` 與 `.git/worktrees/<名稱>`：只列前一個時，commit 仍會被擋。
   - 開放 `.git` 等於讓代理能改 Git 設定與 `.git/hooks`，之後在沙箱外跑 git 也會用到。不想開放時，要寫 `.git` 的命令由使用者自己跑。
   - `paths.task_dir` 預設是家目錄，不要開放整個家目錄：用 `--issue` 只列一張單的暫存，或把 `paths.task_dir` 設成專用目錄。
3. 一律帶 `-c approval_policy=never`。`codex exec` 的預設可能是 `on-request` 加自動審查（`approvals_reviewer=auto_review`）：沙箱外的命令會自動放行，不會問人。`codex exec resume` 不沿用前一次的 `-s` 與 `--add-dir`，要重新帶，而且寫在 `resume` 前面。
4. `D snapshot fetch`、`gh`、連到 GitHub 的 `git fetch` 與 `git push` 要網路，由使用者在自己的終端機跑。代理要自己更新快照時，由使用者把 `D snapshot commands` 的輸出存成檔給它匯入。

## 位置怎麼找

| 位置 | 依序 |
| --- | --- |
| 專案 | `--project`、`DEVFLOW_PROJECT`、從目前目錄往上找 `.devflow/workflow.json` 或 `.git` |
| Skill | 執行中的腳本自己的位置（解析連結後） |
| 資料目錄 | `DEVFLOW_DATA_DIR`、`workflow.local.json`、`workflow.json` 的 `paths.data_dir`、`<家目錄>/<data_dir_name 或 專案名-data>` |
| 其他 `paths.*` | `DEVFLOW_<鍵大寫>`、`workflow.local.json`、`workflow.json` |
| 更新前的備份 | `${XDG_STATE_HOME:-~/.local/state}/dev-workflow/backups` |
| 工具 | `DEVFLOW_TOOL_<名稱大寫>`、`workflow.local.json` 的 `tools`、`PATH` |

`workflow.json` 進 Git，不收絕對路徑；只屬於這台機器的寫在 `.devflow/workflow.local.json`（不進 Git）。相對路徑從管理 checkout 算，各 worktree 用同一份資料；只有 `research_index` 與 `templates_dir` 跟著各 worktree。

專案或 Skill 搬走都不用改設定。例外：git 自己記著 worktree 的絕對位置，專案搬家後在新位置跑一次 `git worktree repair <各 worktree>`。
