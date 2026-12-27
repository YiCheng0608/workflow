# 安裝與設定

需要 Python 3.9 以上與 git；不必裝套件。

1. 安裝（擇一；從任何位置的副本執行都可以，之後可刪掉來源）：

   ```sh
   python3 <來源>/scripts/devflow.py install --target claude-user      # 或 codex-user（~/.agents/skills）
   python3 <來源>/scripts/devflow.py --project <專案> install --target claude-project   # 或 codex-project
   python3 <來源>/scripts/devflow.py install --dest <任意 Skill 目錄>
   ```

   更新加 `--replace`。
2. 在專案根目錄 `D init`；環境和 stock-lab 相近時加 `--profile stock-lab`。
3. 改 `.devflow/workflow.json`，至少設 `github_repo`、`base_branch`、`review.required_checks`、`review.product_paths`、`review.high_risk_paths`。各鍵見 [config](config.md)。
4. `D doctor`：印出每個解析到的位置與問題，exit 0 才算好。
5. `D hook-config --provider claude --scope project`：把輸出併進 `.claude/settings.json`（Codex 是 `.codex/hooks.json`）。Skill 裝在使用者目錄就用 `--scope user`；那個位置沒有 Skill 時不印，因為 hook 找不到腳本會讓代理的每個工具都被擋。沒裝 hook 時，合併、強推、刪資料這些關卡只剩文件。
6. 把 [CI 範例](../assets/ci/github-pr.yml)接進專案，並在 GitHub 的主線規則要求 `review.required_checks`、只收 merge commit、禁止強推。這一步是對外操作，由使用者決定。主線還沒有任何 workflow 檔時，`merge-check` 對主線 CI 只提醒，PR 自己的必要檢查與審查照舊；這時 `snapshot commands` 印的 `gh run list` 會失敗，匯入時不給 `--runs`，檢查前先跑一次完整的 `git fetch`。

## 位置怎麼找

| 位置 | 依序 |
| --- | --- |
| 專案 | `--project`、`DEVFLOW_PROJECT`、從目前目錄往上找 `.devflow/workflow.json` 或 `.git` |
| Skill | 執行中的腳本自己的位置（解析連結後） |
| 資料目錄 | `DEVFLOW_DATA_DIR`、`workflow.local.json`、`workflow.json` 的 `paths.data_dir`、`<家目錄>/<data_dir_name 或 專案名-data>` |
| 其他 `paths.*` | `DEVFLOW_<鍵大寫>`、`workflow.local.json`、`workflow.json` |
| 工具 | `DEVFLOW_TOOL_<名稱大寫>`、`workflow.local.json` 的 `tools`、`PATH` |

`workflow.json` 進 Git，不收絕對路徑；只屬於這台機器的寫在 `.devflow/workflow.local.json`（不進 Git）。相對路徑從管理 checkout 算，各 worktree 用同一份資料；只有 `research_index` 與 `templates_dir` 跟著各 worktree。

專案或 Skill 搬走都不用改設定。例外：git 自己記著 worktree 的絕對位置，專案搬家後在新位置跑一次 `git worktree repair <各 worktree>`。
