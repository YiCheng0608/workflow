# dev-workflow

給 Claude Code 與 Codex 的開發流程 Skill。一個統籌 session 拆需求、派工、審查、合併、結案、發布，多個工程師 session 各自在獨立的 worktree 做事，用 GitHub Issue 與 PR 交接。

規則由命令和 hook 檢查，不只寫在提示裡：審查沒涵蓋目前的 HEAD、CI 沒綠、主線紅、強推、直推主線、讀 `.env`，都會被擋下來。

## 需要什麼

- macOS 或 Linux 的 bash／zsh、Python 3.9 以上、git。不用裝套件。Windows 沒有實測，見[平台差異](.claude/skills/dev-workflow/references/platforms.md)。
- 目標專案在 GitHub 上，並已登入 GitHub CLI（`gh auth status`）。
- Orca 選用。沒有時照樣派工，只是工程師的 terminal 要自己開。

## 快速開始

在你的專案裡執行。這是 Claude Code、專案共用的裝法；Codex 或只給自己用，見[選安裝位置](#選安裝位置)。

**1. 安裝**

```sh
SRC="$(mktemp -d)" && git clone -q --depth 1 https://github.com/YiCheng0608/workflow.git "$SRC" && "$SRC/install.sh" --target claude-project
```

裝好的是獨立的複本，`$SRC` 之後可以刪。

**2. 初始化**

`--product` 填你的產品程式目錄，`--high-risk` 填要獨立審查的（資料庫遷移、部署、排程、金流、權限），都可以重複；沒有高風險的就不寫。

```sh
D() { python3 "$(git rev-parse --show-toplevel)/.claude/skills/dev-workflow/scripts/devflow.py" "$@"; }

D init --product src/ --high-risk migrations/
D hook-config --provider claude --scope project --write
D doctor
```

`init` 從 Git 讀出 repo 與主線，印出來請核對。`doctor` 的 `problems` 要是空的；`warnings` 逐項看過，[下面](#doctor-說什麼)有說明。

**3. 確認 hook 生效**

開一個新的 Claude Code session，請它執行 `cat .env.hook-check`。看到「dev-workflow 擋下」是生效；看到找不到檔案是沒生效。

**4. 提交**

用一般的 PR 把 `.devflow/`、`.claude/skills/dev-workflow/`、`.claude/settings.json` 合併進主線。派工會從遠端的主線另開 worktree，沒合併的檔不會在那裡。

**5. 第一次任務**

在專案開新的 session，輸入：

```text
/dev-workflow 開統籌。我要做：<一句話需求>。先寫成任務 Issue 草稿，跑 triage 與 issue-check 給我看，我同意後再建立 Issue 和派工。
```

接下來會發生的事：

1. 統籌給你看 Issue 草稿，裡面有 3～5 條當天驗得完的驗收條件（AC）。你同意後才建立。
2. 它開獨立的 worktree 與工程師 session。有 Orca 會自動建；沒有就印出命令，由你開 terminal 貼上。
3. 工程師在 Issue 回報開工，做完開 PR。
4. 統籌審查；大 PR 或高風險的另開全新的審查 session。CI 綠、審查通過，`merge-check` 才印合併命令。
5. 合併後主線綠，才結案並清掉 worktree。

付費、刪正式資料、對外操作要你本人在自己的終端機授權，代理不能代替。同一個專案同時只能有一個統籌。沒有 CI 時走不到第 4 步的合併，先看 [CI](#ci)。

## 選安裝位置

| `--target` | 裝到 | 適合 |
| --- | --- | --- |
| `claude-project` | 專案的 `.claude/skills/` | Claude Code，團隊共用（建議） |
| `codex-project` | 專案的 `.agents/skills/` | Codex，團隊共用（建議） |
| `claude-user` | `${CLAUDE_CONFIG_DIR:-~/.claude}/skills/` | Claude Code，只有自己用 |
| `codex-user` | `~/.agents/skills/` | Codex，只有自己用 |

- 不在專案裡執行時加 `--project <專案>`；其他位置用 `--dest <Skill 目錄>`。
- 兩種代理都用：兩個 target 各裝一次。
- 個人安裝：CI 讀不到你家目錄的 Skill，所以不能用 PR 檢查。
- 同一個代理不要專案與個人都裝，兩份版本不同時不容易看出用的是哪一份。

快速開始的第 2 步對應改成：

| | `D` 指向 | init 加 | hook-config |
| --- | --- | --- | --- |
| Codex 專案 | `"$(git rev-parse --show-toplevel)/.agents/skills/…"` | `--provider codex` | `--provider codex --scope project --write` |
| Claude Code 個人 | `"${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/…"` | | `--provider claude --scope user --write` |
| Codex 個人 | `"$HOME/.agents/skills/…"` | `--provider codex` | `--provider codex --scope user --write` |

`…` 都是 `dev-workflow/scripts/devflow.py`。第一次任務在 Codex 輸入 `$dev-workflow`，不是 `/dev-workflow`。

個人安裝的 hook 寫在你的使用者設定，對每個專案與 worktree 都有效，沒有 `.devflow/workflow.json` 的專案直接放行。不要改寫進專案的設定檔再提交：沒裝 Skill 的隊友，代理的每個工具都會被擋。

### Codex 要先核可 hook

Codex 不執行沒核可的 hook，等於沒有防護。專案沒信任時，`codex exec` 只在 stderr 警告 `Untrusted project-local configuration is disabled`，照樣往下跑；**只信任目錄、沒核可 hook 時，沒有任何關於核可的警告**。`clamping SessionEnd hook timeout to 3s` 和核可無關，有沒有核可都會出現。

1. 在專案開互動的 `codex`，信任這個專案（專案的 `.codex/` 要信任後才會載入）。
2. 出現「Hooks need review」時由你本人核可，或輸入 `/hooks`。代理不能代替，也不要用略過核可的參數。
3. 請 Codex 執行 `cat .env.hook-check`，看到「dev-workflow 擋下」才算生效，再用 `codex exec`。

- 在主 checkout 核可一次就好，worktree 共用它的 `.codex/hooks.json` 與核可；每個 worktree 仍要有 Skill。
- 更新 Skill 而 `hooks.json` 沒變，不用重新核可。`hooks.json` 變動後 hook 會停用而且不提示，要重新核可並重驗。
- 以上在 Codex CLI 0.180.0 用模擬模型實測，換版本後重驗一次。

各狀態的行為見 [setup 的「Codex 的 hook 核可」](.claude/skills/dev-workflow/references/setup.md#codex-的-hook-核可)。

### Codex 的沙箱要開放哪些位置

Codex 預設的沙箱寫不進 `.git` 與家目錄，也沒有網路，所以 commit、fetch、派工、結案與預設的資料目錄都會失敗。在要跑 Codex 的那個 checkout 執行 `D preflight`：它列出寫不進去的位置，並印出最少的 `--add-dir`。要不要開放由你決定，工具不會自己改。

- `codex exec` 可能由自動審查放行沙箱外的命令，不會問你。加 `-c approval_policy=never`，沙箱外的請求就一律失敗。
- 開放 `.git` 之後，代理也能改 Git 設定與 `.git/hooks`。不想開放，就自己跑要寫 `.git` 的命令。
- 不要開放整個家目錄；把 `paths.data_dir` 與 `paths.task_dir` 設成專用目錄。
- `gh` 與連到 GitHub 的 `git fetch`、`git push` 在你自己的終端機跑。

細節見 [setup 的「Codex 的沙箱」](.claude/skills/dev-workflow/references/setup.md#codex-的沙箱)。

## doctor 說什麼

`problems` 不是空的就還不能用；`warnings` 不擋，但每一項都要知道為什麼。

| 項目 | 意思與做法 |
| --- | --- |
| `github_repo` 沒有設、本機沒有 `origin/<主線>` | `init` 從 Git 看不出來。改 `.devflow/workflow.json` 的 `github_repo`、`base_branch`，或先 `git fetch` |
| `review.product_paths` 沒設 | 工具分不出產品與文件，會把高風險以外的改動都當產品、要求 Issue。沒有產品程式的 repo 寫 `["!*"]` |
| `review.high_risk_paths` 沒設 | 改遷移或部署都不會要求獨立審查。`init` 只會列 CI、設定與 hook，專案自己的要你補 |
| `treated_as_docs` | 目前會當成文件的位置與檔數，可以不開 Issue。**看到程式目錄在裡面，就補進 `product_paths`** |
| 對不到任何已追蹤的檔 | 路徑寫錯。目錄要以 `/` 結尾，從 Git repo 根目錄寫（monorepo 也是） |
| `required_checks`、`base_ci_workflow` 找不到 | 名稱和 CI 對不上，見下節 |
| hook 指到的位置沒有 Skill | 代理的每個工具都會被擋。重新安裝，或從設定檔拿掉那個 hook |
| 某個位置寫不進去 | 資料目錄、`.git`、worktree 或任務暫存。多半是代理的沙箱，跑 `D preflight` |
| Codex 的 hook 要核可 | `doctor` 看不到核可狀態，裝了就會提醒，用 `cat .env.hook-check` 確認 |

## CI

`merge-check` 要看到 PR 的必要檢查都綠才會放行，所以合併前要先有 CI。兩件事：

**專案自己的測試。** 要在 PR 與主線的 push 都跑。把 `.devflow/workflow.json` 改成你實際的名稱：

| 設定 | 填什麼 | 預設 |
| --- | --- | --- |
| `review.required_checks` | PR 頁面上看到的檢查名稱：job 有 `name` 就是它，沒有就是 job 的 id；matrix 會是 `test (3.12)` 這種 | `["required", "pr"]` |
| `review.base_ci_workflow` | 主線 push 時跑的 workflow，檔案最上面的 `name` | `CI` |

用 matrix 時，加一個 `needs` 全部測試的彙總 job 比較好管，參考這個 repo 的 [ci.yml](.github/workflows/ci.yml)。

**PR 內容檢查**（選用，要專案安裝）。檢查本文、AC 結果與 label。`D` 是快速開始第 2 步定義的，換了 terminal 要先重貼那一行：

```sh
D ci-config --write
gh label create independent-review
```

第一行寫 `.github/workflows/pr.yml`，已有不同內容的同名檔時拒絕、不覆蓋。第二行建高風險 PR 用的 label，已經有就跳過。

不裝這個就把 `pr` 從 `required_checks` 拿掉。

加入 CI 的那個 PR 改到高風險路徑，`pr` 檢查會要求 `Closes #<issue>`、AC 結果與 `independent-review` label：先開一張 Issue，照 [PR 模板](.claude/skills/dev-workflow/assets/templates/pull-request.md)寫。GitHub 的主線規則（必要檢查、只收 merge commit、禁止強推）由你決定要不要開；hook 看不到的情形要靠它。

## 更新與還原

安裝命令可以重跑。同一版不會改任何檔；版本不同或你改過裡面的檔，會列出差異並停下來。確定要更新就加 `--replace`：

```sh
SRC="$(mktemp -d)" && git clone -q --depth 1 https://github.com/YiCheng0608/workflow.git "$SRC" && "$SRC/install.sh" --target claude-project --replace
```

- 換掉之前先備份到 `${XDG_STATE_HOME:-~/.local/state}/dev-workflow/backups/`，並印出還原命令。備份不會自動清。
- 專案安裝也可以直接用 Git 還原那個目錄。
- 不動 `.devflow/`、資料目錄與其他 Skill。`init` 重跑也不改既有設定；`hook-config --write` 只換自己的 hook，其他設定照舊並先備份。
- 更新後跑一次 `D doctor`（`D` 見快速開始第 2 步），新版會多檢查幾項。1.1.0 起，`review.product_paths` 沒設時改動一律當成產品，以前當成文件；`doctor` 也會試寫資料目錄、`.git`、worktree 與任務暫存的位置，寫不進去是 `problems`。

`"$SRC/install.sh" --check` 列出裝在哪裡、哪一版、有沒有舊連結，不改任何檔。

<!-- 舊版 -->
### 從舊的 symlink 安裝升級

這個 repo 以前還有 `task-flow`、`orchestrator`、`intake`、`worktree-setup`、`runtime-preflight`、`auto-commit`、`worktree-teardown`，`install.sh` 會把它們和 `dev-workflow` 一起連結到你的 clone。這些已經移除。在舊 clone 裡 `git pull` 之後：

- `dev-workflow` 的連結繼續能用，會直接變成新版。
- 其他連結失效，代理找不到那些 Skill。

處理方式：

1. `./install.sh --check` 列出舊連結與各自的刪除命令。來源看不出是這個 repo 的會註明，自己確認過再刪。安裝器不會幫你刪。以前用 `--target <自訂目錄>` 裝的不在掃描範圍，要自己用 `ls -l <自訂目錄>` 看。
2. 要把 `dev-workflow` 換成獨立複本：`./install.sh --target claude-user --replace`（Codex 是 `codex-user`）。只換掉連結，不動 clone，並印出還原命令。
3. 還要用舊的 Skill：在另一個 clone 停在移除前的版本，用那一版的安裝器：

   ```sh
   git clone https://github.com/YiCheng0608/workflow.git workflow-old
   cd workflow-old && git checkout aad049f && ./install.sh
   ```

   同名的連結不會被覆蓋，先照第 1 步刪掉失效的。這一版也會連結舊的 `dev-workflow`；那個位置已經有新版時它會跳過。
<!-- /舊版 -->

### 移除

**先拿掉 hook，再刪 Skill。** 順序反了，hook 找不到腳本，代理的每個工具都會被擋。

1. 從 hook 設定檔刪掉命令含 `dev-workflow/scripts/devflow.py` 的項目：專案的 `.claude/settings.json`、`.codex/hooks.json`，或使用者的 `~/.claude/settings.json`、`~/.codex/hooks.json`。
2. 刪掉 `install.sh --check` 列出的 `dev-workflow` 目錄。用了 PR 檢查的話，也要拿掉 `.github/workflows/pr.yml`。
3. 專案的 `.devflow/` 與資料目錄（`doctor` 的 `paths.data`，有承諾、存證與部署紀錄）不需要了再自己刪。

## 文件

| 想知道 | 看 |
| --- | --- |
| 整個流程與每一步的檢查 | [SKILL.md](.claude/skills/dev-workflow/SKILL.md) |
| 安裝的細節、位置怎麼找、搬移專案 | [setup](.claude/skills/dev-workflow/references/setup.md) |
| 每個設定鍵 | [config](.claude/skills/dev-workflow/references/config.md) |
| 統籌、派工、審查、合併、hook 擋什麼 | [coordinator](.claude/skills/dev-workflow/references/coordinator.md)、[delivery](.claude/skills/dev-workflow/references/delivery.md) |
| 結案、發布、研究 | [close](.claude/skills/dev-workflow/references/close.md)、[release](.claude/skills/dev-workflow/references/release.md)、[research](.claude/skills/dev-workflow/references/research.md) |
| 規則來自哪裡、測過什麼、已知限制 | [來源對照](docs/dev-workflow/SOURCE_MAP.md)、[測試證據](docs/dev-workflow/TEST_EVIDENCE.md) |

## 開發

```sh
python3 -B tests/dev-workflow/run.py
python3 -B tests/dev-workflow/simulate.py
```

第一行跑全部測試，最後印出項數；加名稱片段只跑一部分，例如 `test_setup`，沒有符合的會直接失敗。第二行跑從安裝到換手的整條流程。只用 Python 標準庫。修改 Skill 的規則見 [CLAUDE.md](CLAUDE.md)。
