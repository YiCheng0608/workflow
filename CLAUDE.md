# CLAUDE.md（Claude、Codex 等代理共用；`AGENTS.md` 是指向本檔的 symlink）

回話一律 **100% 繁體中文**。

## 這個 repo 是什麼

只放一個 Skill：`dev-workflow`，需求到發布的開發流程。一個統籌、多個工程師 session，以 GitHub Issue／PR 交接，由命令與 hook 檢查派工、審查、合併、結案與發布。規則沿用 stock-lab，對照在 [SOURCE_MAP](docs/dev-workflow/SOURCE_MAP.md)。

| 位置 | 內容 |
| --- | --- |
| `.claude/skills/dev-workflow/` | Skill 的唯一實體：`SKILL.md`（入口）、`references/`（各階段手冊）、`assets/`（預設設定、範本、模板、CI 範例）、`scripts/`（Python 標準庫的工具） |
| `.agents/skills` | 指向 `../.claude/skills` 的 symlink，Codex 讀這裡。改一邊就是改兩邊 |
| `install.sh` | 唯一的安裝入口；實作在 `scripts/devflow/install.py` |
| `.devflow/` | dev-workflow 用在本 repo 自己的設定 |
| `docs/dev-workflow/` | 來源對照與測試證據 |
| `tests/dev-workflow/` | 測試 |

## 測試

- 全部：`python3 -B tests/dev-workflow/run.py`（Python 3.9 以上，約三分鐘）。可加名稱片段只跑一部分，例如 `test_delivery`。
- 從安裝到換手的整條流程：`python3 -B tests/dev-workflow/simulate.py`。
- 兩者都在暫存目錄用自己的 `HOME`。手動試 `init`、`doctor`、`install`、`hook-config --write` 時也要設 `HOME=<暫存目錄>`：它們會寫家目錄。
- 改了規則或預設值，同時更新 [config](.claude/skills/dev-workflow/references/config.md) 與 SOURCE_MAP；改了要遷移的行為，更新 README 的「更新與還原」。
- `.github/workflows/pr.yml` 的步驟要和 `assets/ci/github-pr.yml` 相同，測試會比對。

## 改 Skill 的規則

**Skill 是寫給之後讀它來執行的代理看的，不是寫給現在討論的人看的。** 逐句檢查：這句話只有當時在場的人才看得懂嗎？是就不寫。

不寫的三種：

1. **對著討論中的質疑辯解**，例如「設計如此，不是缺陷」。只陳述規則。
2. **改動前的歷史**，例如「已出現三份不同的宣告」。那是 git 的工作。
3. **還沒做的想法**。放 Issue。

該寫的只有：這一步吃什麼、產什麼、邊界在哪、什麼情況拒絕。理由一句帶過。
