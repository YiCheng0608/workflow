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
   | `project` | `.claude/settings.json`、`.codex/hooks.json` | 要提交；主 checkout 與每個 worktree 都要同時有這個檔和 Skill。缺設定檔，那裡沒有防護；缺 Skill，那裡的工具全部被擋 |
   | `user` | `~/.claude/settings.json`、`~/.codex/hooks.json` | 這個使用者的每個專案；沒有 `.devflow/workflow.json` 的專案放行 |

   設定放好不等於生效，開新的 session 驗一次：
   - Codex 的專案 hook 要先信任專案；所有 hook 都要由使用者在互動畫面親自核可（出現「Hooks need review」，或輸入 `/hooks`），代理不能代為核可，也不要用略過核可的參數。沒核可時 `codex exec` 不提示、不執行 hook，等於沒有防護；所以先核可，再用 `codex exec`。
   - 請代理執行 `cat .env.hook-check`。這個檔不存在，沒生效也不會有影響：看到「dev-workflow 擋下」是生效，看到找不到檔案是沒生效。每一種用法（互動、`exec`、worktree）各驗一次。
4. CI：專案的測試要在 PR 與主線 push 都跑，把實際名稱填進 `review.required_checks` 與 `review.base_ci_workflow`。`D ci-config --write` 把檢查 PR 內容的 workflow 寫到 `.github/workflows/pr.yml`，已有不同內容時拒絕，不加 `--write` 只印出來；Skill 要裝在專案裡並已提交，個人安裝的那份 CI 讀不到。不用它就把 `pr` 從 `required_checks` 拿掉。高風險 PR 要用的 label 先建好：`gh label create independent-review`。
5. `D doctor`：`problems` 是空的（exit 0）才算好；`warnings` 逐項看過；`treated_as_docs` 是目前會當成文件、不要求 Issue 的位置，不該有程式目錄。它看設定與檔案，看不到 Codex 核可了沒，也不會連到 GitHub 核對檢查名稱。
6. 用 PR 把 `.devflow/`、專案裡的 Skill 與 hook 設定合併進主線，再派工。
7. GitHub 的主線規則：要求 `review.required_checks`、只收 merge commit、禁止強推。這是對外操作，由使用者決定。主線還沒有任何 workflow 檔時，`merge-check` 對主線 CI 只提醒，PR 自己的必要檢查與審查照舊；這時 `snapshot commands` 印的 `gh run list` 會失敗，匯入時不給 `--runs`，檢查前先跑一次完整的 `git fetch`。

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
