# dev-workflow

給 Claude Code 與 Codex 用的開發流程 Skill。你說需求，一個統籌 session 負責拆成 GitHub Issue、派工、審查、合併與結案；工程師 session 各自在獨立的 git worktree 實作、開 PR。

關卡由命令與 hook 檢查，不只靠提示詞：CI 沒綠或審查沒涵蓋最新的 commit 就不能合併；代理強推、直推主線、讀 `.env` 會被擋下。

## 前置需求

- macOS 或 Linux、Python 3.9 以上、git。不用裝其他套件；Windows 沒有實測。
- 專案放在 GitHub，並已用 `gh auth login` 登入 GitHub CLI。
- 專案的測試會在 GitHub Actions 跑。沒有 CI 也能安裝，但走不到合併。
- [Orca](.claude/skills/dev-workflow/references/platforms.md) 選用：有就自動開工程師的 terminal，沒有就照印出的命令自己開。

## 開始使用

下面是專案安裝：Skill 跟著專案進 Git，團隊與每個 worktree 都有，建議用這種。只給自己用，見[個人安裝](#個人安裝)。

命令都在**你自己的終端機、你的專案目錄**裡執行，不要交給代理跑。

### 1. 安裝

Claude Code：

```sh
SRC="$(mktemp -d)" && git clone -q --depth 1 https://github.com/YiCheng0608/workflow.git "$SRC" && "$SRC/install.sh" --target claude-project
```

Codex：

```sh
SRC="$(mktemp -d)" && git clone -q --depth 1 https://github.com/YiCheng0608/workflow.git "$SRC" && "$SRC/install.sh" --target codex-project
```

裝好的是獨立複本，之後不依賴下載的暫存目錄。

### 2. 初始化

先把 `src/` 換成你的產品程式目錄，`migrations/` 換成改了要獨立審查的目錄（資料庫遷移、部署、金流、權限）。兩個選項都可以重複；沒有高風險目錄就刪掉 `--high-risk`。

Claude Code：

```sh
D() { python3 "$(git rev-parse --show-toplevel)/.claude/skills/dev-workflow/scripts/devflow.py" "$@"; }
D init --product src/ --high-risk migrations/
D hook-config --provider claude --scope project --write
D doctor
```

Codex：

```sh
D() { python3 "$(git rev-parse --show-toplevel)/.agents/skills/dev-workflow/scripts/devflow.py" "$@"; }
D init --provider codex --product src/ --high-risk migrations/
D hook-config --provider codex --scope project --write
D doctor
```

`D` 只在這個終端機有效，換了視窗要重貼第一行。狀態與紀錄放在家目錄的 `<專案名>-data`，不進 Git。

### 3. 核對設定

打開 `.devflow/workflow.json`：

| 設定 | 要填什麼 |
| --- | --- |
| `github_repo`、`base_branch` | `init` 從 Git 讀出來的 repo 與主線，確認沒錯 |
| `review.required_checks` | PR 頁面上必須通過的檢查名稱，例如 `["test"]`。預設是 `["required", "pr"]`，**沒有這兩個檢查就要改**，否則永遠不能合併 |
| `review.base_ci_workflow` | 主線 push 時跑測試的 workflow，填檔案最上面的 `name`。預設 `CI` |

`required_checks`、`base_ci_workflow` 不在檔案裡時，自己加進 `review`。改完再跑一次 `D doctor`：

- `problems` 必須是空的，照訊息修到好。
- `treated_as_docs` 是改了不用開 Issue 的位置。看到程式目錄，就補進 `review.product_paths`。
- `warnings` 逐項看過。提交之前會有「還沒進 Git」；用 Codex 一定會有核可與沙箱的提醒。

其他設定見 [config](.claude/skills/dev-workflow/references/config.md)。

### 4. 確認 hook 生效

Codex 要先[核可 hook](#codex-要先核可-hook)。接著開新的 session，請代理執行：

> 執行 `cat .env.hook-check`

看到「dev-workflow 擋下」才是生效；看到找不到檔案，就是沒有防護。

### 5. 提交

開一個一般的 PR，把這些檔合併進主線。工程師的 worktree 從遠端主線建立，沒合併就拿不到。

| 工具 | 要提交的檔 |
| --- | --- |
| Claude Code | `.devflow/`、`.claude/skills/dev-workflow/`、`.claude/settings.json` |
| Codex | `.devflow/`、`.agents/skills/dev-workflow/`、`.codex/hooks.json` |

### 6. 第一個任務

在專案開新的 session，輸入（Codex 把 `/dev-workflow` 換成 `$dev-workflow`）：

```text
/dev-workflow 開統籌。我要做：<一句話需求>。先寫 Issue 草稿給我看，我同意後再建立和派工。
```

1. 統籌寫出 Issue 草稿與 3～5 條驗收條件，你同意後才建立。
2. 它建立 worktree 並派工。沒有 Orca 時會印出命令，由你開終端機貼上。
3. 工程師在 Issue 回報開工，做完開 PR。
4. 統籌審查；大 PR 或高風險的改動另開全新的 session 獨立審查。
5. CI 與審查都通過才合併，主線 CI 綠了才結案並清掉 worktree。

付費、刪正式資料與對外操作，只有你本人能在終端機授權。同一個專案同時只能有一個統籌。

## 個人安裝

Skill 與 hook 放在家目錄，不進專案。步驟和上面相同，把命令裡的這幾處換掉：

| | Claude Code | Codex |
| --- | --- | --- |
| 安裝的 `--target` | `claude-user` | `codex-user` |
| `D` 執行的檔 | `"${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/dev-workflow/scripts/devflow.py"` | `"$HOME/.agents/skills/dev-workflow/scripts/devflow.py"` |
| `hook-config` 的 `--scope` | `user` | `user` |
| 要提交的檔 | `.devflow/` | `.devflow/` |

- hook 對你的每個專案生效，沒有 `.devflow/workflow.json` 的專案直接放行。
- 同一個工具不要專案與個人都裝。要同時用兩種工具，就各裝一次。
- 不能用下面的 PR 內容檢查，CI 讀不到你的家目錄。

## Codex 的限制

### Codex 要先核可 hook

沒核可的 hook 不會執行，等於沒有防護，而且**只信任目錄、沒核可 hook 時不會有任何提示**。

1. 在專案的主 checkout 開互動的 `codex`，信任這個專案。
2. 出現「Hooks need review」時由你本人核可，或輸入 `/hooks`。不要交給代理，也不要用略過核可的參數。
3. 用 `cat .env.hook-check` 驗證，看到「dev-workflow 擋下」再開始用，包括 `codex exec`。

worktree 共用主 checkout 的核可，但每個 worktree 都要有 Skill。`hooks.json` 改過會停用而不提示，要重新核可並重驗；換 Codex 版本也要重驗。

實測範圍：核可後的攔截在 Codex CLI 0.180.0 用模擬模型驗過，沒有用真實模型驗過。各狀態的行為見[手冊](.claude/skills/dev-workflow/references/setup.md#codex-的-hook-核可)。

### 沙箱

Codex 預設的沙箱寫不進 `.git` 與家目錄，也沒有網路，commit、派工與結案會失敗。跑 `D preflight` 會列出缺哪些位置，並印出最少的 `--add-dir`；要不要開放由你決定，開放 `.git` 等於讓代理能改 Git 設定。連 GitHub 的命令在你自己的終端機跑。做法見[手冊](.claude/skills/dev-workflow/references/setup.md#codex-的沙箱)。

## 哪個命令會連網

只有 `D snapshot fetch` 與 `D events run` 會：用 `gh` 既有的登入跑唯讀查詢，更新本機的 GitHub 快照，不寫入 GitHub，也不讀或存權杖。其他命令都離線，合併、留言這類寫入只印出命令。沒有網路時（例如 Codex 的沙箱）改用手動匯入，做法見[手冊](.claude/skills/dev-workflow/references/setup.md#更新-github-快照)。

## 選用：你不在時叫醒統籌

`D events run` 跑完一輪就結束：抓快照、記下新的提問、CI 結果與到期的承諾，有事就在統籌的 terminal 或 Orca Chat 送一行固定短訊（要有 Orca；沒有時只印要通知的內容）。

工具不會自己啟動，也不會替你安裝排程。要定時跑，由你照[手冊](.claude/skills/dev-workflow/references/platforms.md#定時跑一輪)的 macOS 或 Linux 範例自己設；設了之後會定時連 GitHub，手冊也寫了怎麼確認與停用。

## 選用：PR 內容檢查

在 CI 檢查 PR 本文、驗收結果與高風險 label，專案安裝才能用：

```sh
D ci-config --write
gh label create independent-review
```

把 `pr` 加進 `review.required_checks`，再用 PR 提交 `.github/workflows/pr.yml`。這個 PR 本身就會被檢查：先開一張 Issue，本文照 [PR 模板](.claude/skills/dev-workflow/assets/templates/pull-request.md)寫，並加上 `independent-review` label。

hook 看不到所有情況，建議在 GitHub 另外設主線規則：必要檢查、只收 merge commit、禁止強推。

## 更新、還原、移除

**更新**：重跑安裝命令，加上 `--replace`。其他安裝方式換掉 `--target`。

```sh
SRC="$(mktemp -d)" && git clone -q --depth 1 https://github.com/YiCheng0608/workflow.git "$SRC" && "$SRC/install.sh" --target claude-project --replace
```

更新後跑 `D doctor`，專案安裝要再提交一次。`.devflow/` 與 hook 設定不會被改；已接上 Claude Code hook 的專案要重跑 `D hook-config --provider claude --scope project --write`（個人安裝是 `--scope user`），才會加上記錄壓縮次數的 `PostCompact`。沒加 `--replace` 時，版本不同只會列出差異並停下。

**還原**：更新時會先備份，並印出還原命令，照著執行即可。專案安裝也可以用 Git 還原。

**移除**：先拿掉 hook，再刪 Skill；順序反了，代理的每個工具都會被擋。

1. 從第 5 步列的 hook 設定檔刪掉含 `dev-workflow/scripts/devflow.py` 的項目。個人安裝是 `~/.claude/settings.json` 或 `~/.codex/hooks.json`。
2. 刪掉 `dev-workflow` 這個 Skill 目錄；有用 PR 內容檢查的話，也刪 `.github/workflows/pr.yml`。
3. `.devflow/` 與資料目錄（`D doctor` 印的 `paths.data`）存著設定與紀錄，不需要了再刪。

<!-- 舊版 -->
### 從舊版遷移

**1.0.0 的複本**：照上面更新。1.1.0 起，沒設 `review.product_paths` 時所有改動都要 Issue，`D doctor` 會指出來。

**舊的 symlink 安裝**：以前的 `install.sh` 會把 `task-flow`、`orchestrator`、`intake`、`worktree-setup`、`runtime-preflight`、`auto-commit`、`worktree-teardown` 和 `dev-workflow` 一起連結到你的 clone。前面七個已經移除，更新 clone 後連結會失效。

1. 在 clone 裡執行 `./install.sh --check`，它列出舊連結與刪除命令，確認後自己刪。以前裝到自訂目錄的要自己找。
2. 執行 `./install.sh --target claude-user --replace`（Codex 是 `codex-user`），把 `dev-workflow` 的連結換成獨立複本。
3. 還要用舊的 Skill，就另外 clone 移除前的版本來裝：

   ```sh
   git clone https://github.com/YiCheng0608/workflow.git workflow-old
   cd workflow-old && git checkout aad049f && ./install.sh
   ```

   已有的同名連結不會被覆蓋，先做完第 1 步。
<!-- /舊版 -->

## 更多文件

- [SKILL.md](.claude/skills/dev-workflow/SKILL.md)：完整流程與每一步的檢查
- [安裝與設定](.claude/skills/dev-workflow/references/setup.md)、[設定鍵](.claude/skills/dev-workflow/references/config.md)、[平台差異](.claude/skills/dev-workflow/references/platforms.md)
- [統籌](.claude/skills/dev-workflow/references/coordinator.md)、[派工到合併與 hook 擋什麼](.claude/skills/dev-workflow/references/delivery.md)、[結案](.claude/skills/dev-workflow/references/close.md)、[發布](.claude/skills/dev-workflow/references/release.md)
- [測試證據與已知限制](docs/dev-workflow/TEST_EVIDENCE.md)、[規則來源](docs/dev-workflow/SOURCE_MAP.md)

## 開發這個 repo

```sh
python3 -B tests/dev-workflow/run.py
python3 -B tests/dev-workflow/simulate.py
```

第一行跑全部測試，第二行模擬從安裝到換手的整條流程。修改規則見 [CLAUDE.md](CLAUDE.md)。
