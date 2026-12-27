# 通用任務引擎

這個 repo 放的是一套與任務類型無關的 agent 工作流程引擎。核心想法是:

> 動態生計畫、靜態跑計畫。

`intake` 依使用者需求現場拆出任務清單、驗證地圖與 review map,經過人類 gate 後凍結成 `manifest`;之後由 `orchestrator` 只照 `manifest`、`cli.js` 與 `decide.js` 的確定性結果推進。引擎不認得任務領域,只認通用欄位、依賴圖與狀態旗標。

## 流程一覽

標準入口是 `task-flow` skill,它把一個需求串完整條流程:

1. `worktree-setup` 建立(或重用)隔離 worktree 與 `<type>/<scope>` 分支。
2. orchestrator 進 intake:把需求原文寫成 `orchestrator/requirement.md`,拆出分析書、任務清單、驗證地圖(`machine` / `no-judge`)、review map(`full` / `focused` / `defer-until-signal`)。
3. **人類 gate**:使用者審 intake 產出——不只確認要做哪些任務,也確認接受哪些任務沒有客觀裁判;沒有明確同意不得放行。
4. manifest 凍結後靜態執行:orchestrator 每輪只問 `cli.js next` / `next-all`,派 worker 產出、依 review map 審查;能機器驗的節點先由 `runtime-preflight` 準備依賴環境再實跑 test,結果經 `cli.js` 記回。
5. 停點只有三種:`clarify`(問使用者,可續跑)、`done`(全部 verified)、`halt`(撞安全護欄)。
6. `done` 後依收尾策略由 `auto-commit` 做本地 Conventional Commit(過程紀錄發孤兒分支 `journal/<scope>`),再由 `worktree-teardown` 安全清理。

各站的完整契約(輸入、產出、邊界、拒絕條件)以各自的 `SKILL.md` 為準;設計原理見 [docs/design-notes/generic-recursive-task-engine.md](docs/design-notes/generic-recursive-task-engine.md)。

## 目錄結構

```text
.
├── CLAUDE.md            # agent 共用指引(AGENTS.md 為 symlink)
├── .claude/
│   └── skills/          # skill 樹的唯一實體
│       ├── task-flow/
│       ├── orchestrator/    # SKILL.md + references/ + scripts/(cli.js、decide.js、tests)
│       ├── intake/
│       ├── worktree-setup/
│       ├── runtime-preflight/
│       ├── auto-commit/
│       ├── worktree-teardown/
│       └── dev-workflow/    # 獨立的 Issue／PR 開發流程,不經引擎
├── .agents/
│   └── skills -> ../.claude/skills   # Codex / 其他 runtime 共用同一份
├── .devflow/            # dev-workflow 在本 repo 的設定
├── .github/workflows/   # CI(測試)與 PR(PR 內容檢查)
├── tests/
│   └── dev-workflow/    # dev-workflow 的測試
└── docs/
    ├── design-notes/
    │   └── generic-recursive-task-engine.md
    └── dev-workflow/    # 來源對照與測試證據
```

## 安裝

在本 repo 內工作不需安裝,專案層 skills 直接生效。要在**自己的專案**裡使用這套流程,把 skills 裝進個人 skills 目錄即可,對所有專案生效,**不限定哪一種 agent**:

```sh
git clone <本 repo> ~/tools/automation
cd ~/tools/automation
./install.sh
```

`install.sh` 會出選單(↑↓ 移動、Enter 確認、q 取消)讓你依自己用的 agent 選擇安裝位置:

| 目錄 | 誰會讀 |
|---|---|
| `~/.agents/skills/` | 跨 agent 通用約定:Codex、Gemini CLI、Cursor、opencode、Amp、Crush 等 |
| `~/.claude/skills/` | Claude Code(它只讀自己的目錄) |

symlink 指向本 clone,不存在第二份要同步的拷貝。其他行為:

- **更新**:在 clone 目錄 `git pull` 即可,裝過的 agent 立刻吃到新版。
- **兩種都用**:再跑一次選另一個位置即可(冪等,重跑安全)。
- **移除**:`./install.sh --uninstall`,只刪指向本 repo 的 symlink,不動其他 skill。
- **撞名保護**:目標位置已有同名檔案時警告並跳過,不覆蓋。
- **其他 runtime / 非互動**:`./install.sh --target <dir>`(可重複)跳過選單直接裝進指定目錄。

兩件事先知道:

1. 本 repo 的 `CLAUDE.md` 只在本 repo 目錄內生效,**不會**影響你自己專案的 CLAUDE.md / AGENTS.md;skill 執行所需的規則全部自足於各 `SKILL.md`。
2. 個人 skill 會覆蓋**同名**的專案 skill。本套 skill 名稱較通用(`intake`、`orchestrator`…),若你的專案已有同名 skill,安裝前請先確認。

## 主要元件

| 元件 | 職責 |
|---|---|
| `task-flow` | 外層入口;決定 worktree 與收尾策略、呼叫 orchestrator、轉問 human gate。 |
| `orchestrator` | 引擎編排器;讀 `orchestrator/manifest.json`,呼叫 `cli.js`,派 worker / reviewer,記回結果。 |
| `intake` | 動態規劃角色;拆任務清單、依賴、驗證地圖與 review map。 |
| `worktree-setup` | 建立或重用隔離 git worktree 與 `<type>/<scope>` 分支。 |
| `runtime-preflight` | 測試前準備 worktree 內 runtime 依賴投影;只共享安全的 cache / store。 |
| `auto-commit` | 在當前分支建立本地 Conventional Commit;過程紀錄發 `journal/<scope>`。 |
| `worktree-teardown` | 安全移除隔離 worktree;有未提交工作即拒絕。 |
| `dev-workflow` | 獨立於引擎的 Issue／PR 開發流程;派工、審查、合併、結案、發布的檢查。 |

## dev-workflow

`dev-workflow` 管 Issue 到發布的開發流程:一個統籌、多個工程師 session,用 GitHub Issue／PR 交接,由命令與 hook 檢查派工、審查、合併、結案與發布。需要 Python 3.9 以上與 git。

- **和 `task-flow` 的差別**:`task-flow` 在本地把一個需求跑完(intake → 人類 gate → worker / reviewer → 本地 commit),不碰 remote;`dev-workflow` 管多張 Issue、多個 session 的協作與 PR 合併。兩者互不呼叫。
- **安裝**:上面的 `install.sh` 會一併連結;只裝這一個、要獨立拷貝時用 `python3 .claude/skills/dev-workflow/scripts/devflow.py install --target claude-user`(同一位置擇一)。接著照[安裝與設定](.claude/skills/dev-workflow/references/setup.md)在專案裡初始化。
- **文件**:[SKILL.md](.claude/skills/dev-workflow/SKILL.md)、[來源對照](docs/dev-workflow/SOURCE_MAP.md)、[測試證據](docs/dev-workflow/TEST_EVIDENCE.md)。

## 測試

引擎回歸測試不依賴框架,全綠時 exit code 為 `0`:

```sh
node .claude/skills/orchestrator/scripts/cli.test.js
node .claude/skills/orchestrator/scripts/decide.test.js
```

dev-workflow 的測試只用 Python 標準庫(可加測試名稱片段只跑一部分):

```sh
python3 -B tests/dev-workflow/run.py
```

改過 `cli.js` / `decide.js`:先 `node --check` 過語法,再跑上面兩支。CLI 的完整介面與使用約束見 `orchestrator/SKILL.md`;修改或新增 skill 的規則見 [CLAUDE.md](CLAUDE.md)。
