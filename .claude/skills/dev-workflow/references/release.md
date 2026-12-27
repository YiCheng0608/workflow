# 發布與回退

## 發布

1. 改動已合併、主線 CI 綠。在那個 commit 打 annotated tag 並推上；之後不移動、不刪，要修就打下一個。
2. 讀正式環境狀態，存成 JSON：

   ```json
   {"at": "2026-01-02T09:00:00+08:00", "running_jobs": [], "schema": "current"}
   ```

   `schema` 是 `current`、`behind`（正式資料比這版舊）或 `ahead`。
3. `D release check <tag> --remote-tag <git ls-remote 的輸出> --status <狀態檔>`。拒絕時正式環境沒有動；過了印部署命令。只有那個 commit 自己的 CI 會擋；提醒 tag 不在主線、不是 annotated 或主線最新 CI 紅時，先確認要發的真的是這版。
4. 部署、跑讀回命令，把讀到的版本加進狀態檔的 `"readback": {"tag", "commit"}`，再 `D release record <tag> --result ok --status <檔> --url <留言>`。讀回不符不記成功。

設了 `needs_user_approval` 時，每次部署前要使用者 `authorize grant --action external-operation --target "deploy <tag>"`。

## schema 落後

1. 停下會寫資料的工作。
2. 新備份放 `<backup_dir>/pre-<tag>-<日期>/`，寫 `SHA256SUMS`。
3. `D release backup-check pre-<tag>-<日期>`：驗過才列出可刪的舊備份。先有新的才刪舊的；刪備份要本人授權。
4. 用新版程式升級、驗證，再從 release check 重來。

## 回退

`D release check <前一版> --rollback --status <檔>`：只收部署過的版本，主線紅或 GitHub 讀不到都不擋。migration 不會倒退：`schema` 是 `ahead` 時先從升級前的備份還原。做完一樣讀回並記錄。
